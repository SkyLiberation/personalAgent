from __future__ import annotations

from personal_agent.application.bash_execution.models import (
    BashArgs,
    BashExecutionAuthorization,
    BashExecutionProfile,
    BashInputScope,
    BashJobAccepted,
    BashJobSource,
    BashShellArgs,
)
from personal_agent.application.bash_execution.ports import BashBackgroundJobPort
from personal_agent.application.workspace.sandbox import WorkspacePolicies
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.prompt_registry import PromptCatalog

from ..bash_authorization import delegated_bash_parent, require_bash_authorization
from ..budget import execution_available, execution_budget
from personal_agent.plugins.core.tools.durable_tools import (
    DurableToolPolicy,
    admission_fields,
    require_execution_budget,
)
from ..errors import ConversationOperationConflict, ConversationTurnBlocked
from ..models import (
    ActionObservation,
    DelegatedTurnSource,
    EffectiveToolCapability,
    InteractionTrace,
)
from ..ports import ConversationRevisionStore
from ..records import AcceptedBashToolRequest, AcceptedToolRequest
from ..records.bash import job_charges
from ..resource_projection import bash_workspace_files
from ..todo import TodoItemRef
from personal_agent.plugins.core.tools.step import ToolStepCall, ToolStepHandler


def bash_step_handler(
    policies: WorkspacePolicies, prompts: PromptCatalog, schema: type[BashShellArgs],
) -> ToolStepHandler:
    def project(tool: EffectiveToolCapability, trace: InteractionTrace, _platform: str) -> EffectiveToolCapability:
        scope = ExecutionScope(principal=trace.principal, session_id=trace.session_id, turn_id=trace.turn_id)
        policy = policies.resolve_bash(scope)
        writable = ", ".join(root.logical_root for root in policy.roots if root.writable) or "—"
        readonly = ", ".join(root.logical_root for root in policy.roots if not root.writable)
        hint = prompts.render(
            "bash_execution.sandbox_policy", mode=policy.mode, writable=writable, readonly=readonly,
        )
        return tool.model_copy(update={
            "description": f"{tool.description}\n\n{hint}", "input_schema": schema.model_json_schema(),
        })

    return ToolStepHandler("bash_sandbox.v1", tool_names=frozenset({"bash"}), project=project)


class BashPolicy(DurableToolPolicy):
    name = "bash"

    def __init__(self, journal: ConversationRevisionStore,
                 prompts: PromptCatalog, profile: BashExecutionProfile, authorization: BashExecutionAuthorization | None,
                 jobs: BashBackgroundJobPort | None, sandbox_policies: WorkspacePolicies, *, available: bool) -> None:
        super().__init__(journal, prompts)
        self._available = available
        self._profile = profile
        self._authorization = authorization
        self._jobs = jobs
        self._sandbox_policies = sandbox_policies

    def has_execution_permission(self, trace: InteractionTrace | None) -> bool:
        if not self._available or trace is None or trace.bash_profile_digest is None:
            return False
        if isinstance(trace.input_source, DelegatedTurnSource):
            return delegated_bash_parent(trace.input_source, self._authorization, self._journal) is not None
        return True

    def visible(self, trace: InteractionTrace) -> bool:
        if not self.has_execution_permission(trace):
            return False
        budget = execution_budget(trace, self._journal, deferred=job_charges(self._jobs))
        if trace.bash_authorization_digest is not None:
            require_bash_authorization(trace, self._authorization, self._journal)
        elif (self._authorization is not None or trace.principal != self._profile.authorized_principal
              or trace.deployment_digest != self._profile.deployment_digest):
            return False
        return execution_available(trace, budget)

    def dispatch_rejection(self, trace: InteractionTrace, action_id: str) -> dict[str, object] | None:
        if not self._available and not self.can_read_existing_execution(trace, action_id):
            return {"ok": False, "error_kind": "permission", "data": None, "evidence": [],
                    "error": self._prompts.render("bash_execution.sandbox_unavailable")}
        return super().dispatch_rejection(trace, action_id)

    def input_scope(self, trace: InteractionTrace) -> BashInputScope:
        authorization = self._authorization
        if authorization is not None and trace.bash_authorization_digest == authorization.authorization_digest:
            if authorization.workspace is not None:
                return "attachments"
            if authorization.retain_task_workspace:
                return "task"
        return "history"

    def prepare(self, call: ToolStepCall, todo_item: TodoItemRef | None) -> AcceptedBashToolRequest:
        if not self._available:
            raise PermissionError(self._prompts.render("bash_execution.sandbox_unavailable"))
        args = BashArgs.model_validate(call.action.arguments, context=self._prompts)
        if args.run_in_background and self._jobs is None:
            raise PermissionError(self._prompts.render("bash_execution.background.denied"))
        trace = self._journal.get(call.scope.turn_id)
        if trace is None:
            raise ConversationOperationConflict("Bash action requires a current conversation run")
        if isinstance(trace.input_source, DelegatedTurnSource) and (
            args.run_in_background or not self.has_execution_permission(trace)
        ):
            raise PermissionError("当前委派任务没有此 Bash 执行授权")
        return AcceptedBashToolRequest(
            **admission_fields(call, args, todo_item), arguments=args,
            sandbox_policy=self._sandbox_policies.resolve_bash(call.scope),
        )

    def freeze(self, trace: InteractionTrace, request: AcceptedToolRequest) -> AcceptedBashToolRequest:
        if not isinstance(request, AcceptedBashToolRequest):
            raise TypeError("Bash requires its own accepted request")
        require_execution_budget(trace, trace.bash_profile_digest)
        files = bash_workspace_files(trace, self._journal, input_scope=self.input_scope(trace))
        return request.model_copy(update={"workspace_files": files})

    def recover_observation(self, trace: InteractionTrace, request: AcceptedToolRequest) -> ActionObservation | None:
        if not isinstance(request, AcceptedBashToolRequest) or not request.command or not request.command.background_parent:
            return None
        if self._jobs is None:
            raise ConversationTurnBlocked(trace.turn_id)
        job = self._jobs.get(request.command.command_digest)
        if job is None:
            return None
        if job.source != BashJobSource.from_command(request.command):
            raise ConversationOperationConflict("后台执行来源与已受理命令不符")
        if job.admission == "pending":
            raise ConversationTurnBlocked(trace.turn_id)
        accepted = job.admission == "accepted"
        payload = ({"ok": True, "data": BashJobAccepted(job_ref=request.command.job_ref).model_dump(mode="json")}
                   if accepted else {"ok": False, "error": self._prompts.render("bash_execution.background.denied")})
        return ActionObservation(kind="tool_result", action_id=request.action_id, capability_id=request.tool_name,
                                 todo_item=request.todo_item, status="succeeded" if accepted else "failed", payload=payload)
