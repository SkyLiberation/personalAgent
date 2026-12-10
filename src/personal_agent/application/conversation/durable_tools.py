"""Conversation admission and recovery for tools with durable requests."""

from typing import ClassVar

from pydantic import BaseModel

from personal_agent.application.artifacts.models import ArtifactWriteReceipt
from personal_agent.application.bash_execution.models import (
    BashArgs, BashBackgroundShellArgs, BashExecutionAuthorization, BashInputScope, BashJobAccepted, BashJobSource, BashShellArgs,
)
from personal_agent.application.bash_execution.ports import BashBackgroundJobPort
from personal_agent.application.retrieval_experiment.models import ExperimentRecord, ExperimentToolArgs, RetrievalDeployment
from personal_agent.application.text_edit import LiteralTextEdit
from personal_agent.application.workspace.files import WORKSPACE_EDIT
from personal_agent.application.workspace.sandbox import WorkspacePolicies
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.prompt_registry import PromptCatalog

from .bash_authorization import delegated_bash_parent, require_bash_authorization
from .budget import ConversationBudget, deadline_elapsed, execution_budget
from .todo import TodoItemRef
from .errors import ConversationOperationConflict, ConversationTurnBlocked
from .execution_records import record_artifact_result
from .models import (
    AcceptedArtifactToolRequest, AcceptedBashToolRequest, AcceptedToolRequest, ActionObservation, DecisionFeedback,
    AcceptedWorkspaceEditToolRequest, DelegatedTurnSource, InteractionTrace, ToolCallInterval, ToolCallProposal,
)
from .ports import ConversationRevisionStore, InteractionArtifactPort
from .resource_projection import readable_resource_refs
from .tool_admission import ConversationToolAdmission, accepted_tool_request, check_tool_binding
from .tool_requests import WriteArtifactArgs
from .tool_step import ToolStepCall
from .workspace_file_tools import WorkspaceFileContribution


class _DurableTool:
    name: ClassVar[str]
    argument_type: ClassVar[type[WriteArtifactArgs | ExperimentToolArgs | BashArgs | LiteralTextEdit]]
    model_arguments: ClassVar[type[BaseModel] | None] = None

    def __init__(self, journal: ConversationRevisionStore, admission: ConversationToolAdmission,
                 prompts: PromptCatalog) -> None:
        self._journal = journal
        self._admission = admission
        self._prompts = prompts

    def has_execution_permission(self, trace: InteractionTrace | None) -> bool:
        return True

    def visible(self, trace: InteractionTrace) -> bool:
        return self.has_execution_permission(trace)

    def accept(self, call: ToolStepCall, *, todo_item: TodoItemRef | None, interval: ToolCallInterval) -> None:
        action = call.action
        self._admission.accept_tool_request(
            execution_scope=call.scope, action_id=action.action_id, origin=call.origin, binding=action.binding,
            arguments=self.argument_type.model_validate(action.arguments, context=self._prompts),
            todo_item=todo_item, interval=interval,
        )

    def execution_record(self, trace: InteractionTrace, action_id: str) -> AcceptedBashToolRequest | ExperimentRecord | None:
        return None

    def requires_reconciliation(self, trace: InteractionTrace, action_id: str) -> bool:
        record = self.execution_record(trace, action_id)
        return record is not None and _command_unsettled(trace, record)

    def can_read_existing_execution(self, trace: InteractionTrace, action_id: str) -> bool:
        record = self.execution_record(trace, action_id)
        if record is None:
            return False
        if isinstance(record, AcceptedBashToolRequest) and record.command is not None and record.command.background_parent:
            return False
        return (record.receipt is not None and record.receipt.status != "unknown") or (
            record.command is not None and record.execution is not None)

    def dispatch_rejection(self, trace: InteractionTrace, action_id: str) -> dict[str, object] | None:
        if deadline_elapsed(trace.run_deadline_at):
            record = self.execution_record(trace, action_id)
            if record is None or record.command is None:
                return {
                    "ok": False, "error_kind": "permission", "data": None, "evidence": [],
                    "error": self._prompts.render("conversation.service.experiment_mutation_deadline"),
                }
        return None

    @staticmethod
    def accepted_digest(trace: InteractionTrace, call: ToolStepCall) -> str:
        request = accepted_tool_request(trace, call.scope, call.action.action_id)
        if request.origin != call.origin:
            raise ConversationOperationConflict("派发来源与已接受工具请求不一致")
        return request.request_digest

    def recover_observation(self, trace: InteractionTrace, request: AcceptedToolRequest) -> ActionObservation | None:
        return None

    def record_success(self, scope: ExecutionScope, action_id: str, result: dict[str, object]) -> None:
        pass

    def record_failure(self, scope: ExecutionScope, observation: ActionObservation) -> None:
        pass


def _command_unsettled(trace: InteractionTrace, record: ExperimentRecord | AcceptedBashToolRequest) -> bool:
    if isinstance(record, AcceptedBashToolRequest) and record.command is not None and record.command.background_parent is not None:
        return False
    if record.execution is None and trace.dispatch_cancelled(record.action_id, record.request_digest):
        return False
    return record.command is not None and (record.receipt is None or record.receipt.status == "unknown")


class _ArtifactWrite(_DurableTool):
    name = "write_artifact"
    argument_type = WriteArtifactArgs

    def __init__(self, journal: ConversationRevisionStore, admission: ConversationToolAdmission,
                 prompts: PromptCatalog, artifact_port: InteractionArtifactPort | None) -> None:
        super().__init__(journal, admission, prompts)
        self._artifact_port = artifact_port

    def dispatch_rejection(self, trace: InteractionTrace, action_id: str) -> dict[str, object] | None:
        accepted = next((item for item in trace.accepted_tool_requests if item.action_id == action_id), None)
        if isinstance(accepted, AcceptedArtifactToolRequest) and accepted.receipt is None and accepted.failure is None:
            check_tool_binding(trace, accepted)
        return super().dispatch_rejection(trace, action_id)

    def recover_observation(self, trace: InteractionTrace, request: AcceptedToolRequest) -> ActionObservation | None:
        if not isinstance(request, AcceptedArtifactToolRequest):
            raise TypeError("Artifact recovery requires its accepted request")
        if request.failure is not None:
            return request.failure
        receipt = request.receipt
        if receipt is None and self._artifact_port is not None:
            receipt = self._artifact_port.recover_draft(
                execution_scope=request.execution_scope, tool_call_id=request.action_id,
                request=request.arguments.request, allowed_resource_refs=readable_resource_refs(trace, self._journal),
            )
            if receipt is not None:
                self._record_receipt(request.execution_scope, request.action_id, receipt)
        if receipt is None:
            return None
        return ActionObservation(
            kind="tool_result", action_id=request.action_id, capability_id=request.tool_name,
            status="succeeded", todo_item=request.todo_item,
            execution_request_digest=canonical_digest({
                "tool_name": request.tool_name, "arguments": request.arguments.model_dump(mode="json"),
            }),
            payload={"ok": True, "data": receipt.model_dump(mode="json"), "evidence": []},
        )

    def record_success(self, scope: ExecutionScope, action_id: str, result: dict[str, object]) -> None:
        self._record_receipt(scope, action_id, ArtifactWriteReceipt.model_validate(result["data"]))

    def _record_receipt(self, scope: ExecutionScope, action_id: str, receipt: ArtifactWriteReceipt) -> None:
        record_artifact_result(self._journal, execution_scope=scope, action_id=action_id, receipt=receipt)

    def record_failure(self, scope: ExecutionScope, observation: ActionObservation) -> None:
        record_artifact_result(self._journal, execution_scope=scope, action_id=observation.action_id, failure=observation)


class _RetrievalExperiment(_DurableTool):
    name = "retrieval_experiment"
    argument_type = ExperimentToolArgs

    def has_execution_permission(self, trace: InteractionTrace | None) -> bool:
        return trace is not None and trace.deployment_digest is not None

    def execution_record(self, trace: InteractionTrace, action_id: str) -> ExperimentRecord | None:
        return next((record for record in trace.experiment_records if record.action_id == action_id), None)


class _WorkspaceEdit(_DurableTool):
    name = WORKSPACE_EDIT
    argument_type = LiteralTextEdit

    def __init__(self, journal: ConversationRevisionStore, admission: ConversationToolAdmission,
                 prompts: PromptCatalog, files: WorkspaceFileContribution) -> None:
        super().__init__(journal, admission, prompts)
        self._files = files

    def accept(self, call: ToolStepCall, *, todo_item: TodoItemRef | None, interval: ToolCallInterval) -> None:
        self._admission.accept_tool_request(
            execution_scope=call.scope, action_id=call.action.action_id, origin=call.origin, binding=call.action.binding,
            arguments=LiteralTextEdit.model_validate(call.action.arguments), todo_item=todo_item, interval=interval,
            sandbox_policy=self._files.policies.resolve(call.scope),
        )

    @staticmethod
    def _request(trace: InteractionTrace, action_id: str) -> AcceptedWorkspaceEditToolRequest | None:
        return next((request for request in trace.accepted_tool_requests
                     if isinstance(request, AcceptedWorkspaceEditToolRequest) and request.action_id == action_id), None)

    def requires_reconciliation(self, trace: InteractionTrace, action_id: str) -> bool:
        request = self._request(trace, action_id)
        return request is not None and request.command is not None and request.receipt is None

    def can_read_existing_execution(self, trace: InteractionTrace, action_id: str) -> bool:
        request = self._request(trace, action_id)
        return request is not None and (request.command is not None or request.failure is not None)

    def dispatch_rejection(self, trace: InteractionTrace, action_id: str) -> dict[str, object] | None:
        request = self._request(trace, action_id)
        if request is not None and request.command is None and deadline_elapsed(trace.run_deadline_at):
            return {
                "ok": False, "error_kind": "permission", "data": None, "evidence": [],
                "error": self._prompts.render("workspace.file.deadline"),
            }
        return None

    def recover_observation(self, trace: InteractionTrace, request: AcceptedToolRequest) -> ActionObservation | None:
        if not isinstance(request, AcceptedWorkspaceEditToolRequest):
            raise TypeError("workspace recovery requires its accepted request")
        if request.failure is not None:
            return request.failure
        receipt = self._files.recover(request)
        if receipt is None:
            return None
        payload = ({"ok": True, "data": receipt.result.model_dump(mode="json"), "evidence": []}
                   if receipt.result is not None else
                   {"ok": False, "error": receipt.error, "error_kind": receipt.error_kind, "evidence": []})
        return ActionObservation(
            kind="tool_result", action_id=request.action_id, capability_id=request.tool_name,
            todo_item=request.todo_item, status=receipt.status, evidence_eligible=receipt.status != "unknown",
            execution_request_digest=canonical_digest({
                "tool_name": request.tool_name, "arguments": request.arguments.model_dump(mode="json"),
            }),
            payload=payload,
        )

    def record_failure(self, scope: ExecutionScope, observation: ActionObservation) -> None:
        if observation.status == "failed":
            self._files.records.reject(scope, observation)


class _Bash(_DurableTool):
    name = "bash"
    argument_type = BashArgs
    model_arguments = BashShellArgs

    def __init__(self, journal: ConversationRevisionStore, admission: ConversationToolAdmission,
                 prompts: PromptCatalog, deployment: RetrievalDeployment | None, authorization: BashExecutionAuthorization | None,
                 jobs: BashBackgroundJobPort | None, sandbox_policies: WorkspacePolicies | None) -> None:
        super().__init__(journal, admission, prompts)
        self._deployment = deployment
        self._authorization = authorization
        self._jobs = jobs
        self._sandbox_policies = sandbox_policies

    def has_execution_permission(self, trace: InteractionTrace | None) -> bool:
        if trace is None or trace.bash_profile_digest is None:
            return False
        if isinstance(trace.input_source, DelegatedTurnSource):
            return delegated_bash_parent(trace.input_source, self._authorization, self._journal) is not None
        return True

    def visible(self, trace: InteractionTrace) -> bool:
        if not self.has_execution_permission(trace):
            return False
        budget = execution_budget(trace, self._journal, bash_jobs=self._jobs)
        if trace.bash_authorization_digest is not None:
            require_bash_authorization(trace, self._authorization, self._journal)
        elif (self._deployment is None or trace.principal != self._deployment.authorized_principal
              or trace.deployment_digest != self._deployment.deployment_digest):
            return False
        return ConversationBudget.execution_available(trace, budget)

    def input_scope(self, trace: InteractionTrace) -> BashInputScope:
        authorization = self._authorization
        if authorization is not None and trace.bash_authorization_digest == authorization.authorization_digest:
            if authorization.workspace is not None:
                return "attachments"
            if authorization.retain_task_workspace:
                return "task"
        return "history"

    def accept(self, call: ToolStepCall, *, todo_item: TodoItemRef | None, interval: ToolCallInterval) -> None:
        action = call.action
        scope = call.scope
        trace = self._journal.get(scope.turn_id)
        if trace is None or self._sandbox_policies is None:
            raise ConversationOperationConflict("Bash action requires a current conversation run with sandbox policies")
        arguments = BashArgs.model_validate(action.arguments, context=self._prompts)
        if isinstance(trace.input_source, DelegatedTurnSource) and (
                arguments.run_in_background or not self.has_execution_permission(trace)):
            raise PermissionError("当前委派任务没有此 Bash 执行授权")
        self._admission.accept_tool_request(
            execution_scope=scope, action_id=action.action_id, origin=call.origin, binding=action.binding,
            arguments=arguments,
            todo_item=todo_item, interval=interval,
            bash_input_scope=self.input_scope(trace),
            sandbox_policy=self._sandbox_policies.resolve_bash(scope),
        )

    def execution_record(self, trace: InteractionTrace, action_id: str) -> AcceptedBashToolRequest | None:
        return next((request for request in trace.accepted_tool_requests
                     if isinstance(request, AcceptedBashToolRequest) and request.action_id == action_id), None)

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

class ConversationDurableTools:
    def __init__(
        self, *, journal: ConversationRevisionStore, artifact_port: InteractionArtifactPort | None,
        experiment_deployment: RetrievalDeployment | None, bash_authorization: BashExecutionAuthorization | None,
        prompts: PromptCatalog, bash_jobs: BashBackgroundJobPort | None = None,
        workspace_files: WorkspaceFileContribution | None = None,
        sandbox_policies: WorkspacePolicies | None = None,
    ) -> None:
        admission = ConversationToolAdmission(journal)
        self._journal = journal
        self._prompts = prompts
        self._bash = _Bash(journal, admission, prompts, experiment_deployment, bash_authorization, bash_jobs, sandbox_policies)
        self._policies: dict[str, _DurableTool] = {
            policy.name: policy for policy in (
                self._bash, _RetrievalExperiment(journal, admission, prompts),
                _ArtifactWrite(journal, admission, prompts, artifact_port),
            )
        }
        if workspace_files is not None:
            self._policies[WORKSPACE_EDIT] = _WorkspaceEdit(journal, admission, prompts, workspace_files)

    def policy(self, tool_name: str) -> _DurableTool | None:
        return self._policies.get(tool_name)

    def recovery_policy(self, request: AcceptedToolRequest) -> _DurableTool:
        return self._policies[request.tool_name]

    def allows(self, tool_name: str, trace: InteractionTrace) -> bool:
        policy = self.policy(tool_name)
        return policy is None or policy.visible(trace)

    def model_input_schema(self, tool_name: str, input_schema: dict) -> dict:
        if tool_name == self._bash.name and "run_in_background" in input_schema.get("properties", {}):
            return BashBackgroundShellArgs.model_json_schema()
        policy = self.policy(tool_name)
        return policy.model_arguments.model_json_schema() if policy and policy.model_arguments else input_schema

    def permission_feedback(self, action: ToolCallProposal, *, run_ref: str) -> DecisionFeedback | None:
        policy = self.policy(action.tool_name)
        if policy is None or policy.has_execution_permission(self._journal.get(run_ref)):
            return None
        return DecisionFeedback(
            action_id=action.action_id, reason_code="capability_missing",
            message=self._prompts.render("conversation.service.execution_permission_missing"),
            immutable_fields=("action_id",),
            required_repair=self._prompts.render("conversation.service.execution_permission_repair"),
            disposition="fail_closed",
        )

    @staticmethod
    def has_unsettled_commands(trace: InteractionTrace) -> bool:
        return any(_command_unsettled(trace, record) for record in trace.experiment_records) or any(
            (isinstance(request, AcceptedBashToolRequest) and _command_unsettled(trace, request))
            or (isinstance(request, AcceptedWorkspaceEditToolRequest) and request.command is not None and request.receipt is None)
            for request in trace.accepted_tool_requests
        )
