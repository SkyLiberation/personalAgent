"""Accept scoped tool requests and enforce their immutable request binding."""

from personal_agent.application.bash_execution.models import BashArgs, BashInputScope
from personal_agent.application.retrieval_experiment.models import ExperimentToolArgs
from personal_agent.application.text_edit import LiteralTextEdit
from personal_agent.application.workspace.files import WORKSPACE_EDIT
from personal_agent.application.workspace.sandbox import EffectiveSandboxPolicy
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool import ToolBindingIdentity
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.contracts.tool_runtime import accepted_tool_request_digest

from .todo import TodoItemRef
from .errors import ConversationOperationConflict
from .context_materialization import FILE_READ_CAPABILITIES
from .models import (
    AcceptedArtifactToolRequest, AcceptedBashToolRequest, AcceptedExperimentToolRequest, AcceptedToolRequest,
    AcceptedWorkspaceEditToolRequest, InteractionTrace, ToolCallInterval,
)
from .ports import ConversationRevisionStore
from .resource_projection import bash_workspace_files
from .tool_requests import WriteArtifactArgs


JOB_RESULT_TOOLS = FILE_READ_CAPABILITIES | {"job_output", "job_list"}


def turn_allows_tool(trace: InteractionTrace, name: str, *, read_only: bool, planning_safe: bool) -> bool:
    restrictions = trace.execution_restrictions
    if trace.job_result is not None and (name not in JOB_RESULT_TOOLS or not read_only):
        return False
    report_goal_status = trace.goal_round is not None and name == "update_goal"
    return ("paused" not in restrictions and ("read_only" not in restrictions or read_only or report_goal_status)
            and ("plan_review" not in restrictions or planning_safe))


class ConversationToolAdmission:
    def __init__(self, journal: ConversationRevisionStore) -> None:
        self._journal = journal

    def accept_tool_request(
        self,
        *,
        execution_scope: ExecutionScope,
        action_id: str,
        origin: ModelToolOrigin,
        binding: ToolBindingIdentity,
        arguments: WriteArtifactArgs | ExperimentToolArgs | BashArgs | LiteralTextEdit,
        todo_item: TodoItemRef | None,
        interval: ToolCallInterval,
        bash_input_scope: BashInputScope = "history",
        sandbox_policy: EffectiveSandboxPolicy | None = None,
    ) -> AcceptedToolRequest:
        if isinstance(arguments, WriteArtifactArgs):
            tool_name, request_type = "write_artifact", AcceptedArtifactToolRequest
        elif isinstance(arguments, ExperimentToolArgs):
            tool_name, request_type = "retrieval_experiment", AcceptedExperimentToolRequest
        elif isinstance(arguments, BashArgs):
            tool_name, request_type = "bash", AcceptedBashToolRequest
        elif isinstance(arguments, LiteralTextEdit):
            tool_name, request_type = WORKSPACE_EDIT, AcceptedWorkspaceEditToolRequest
        else:
            raise TypeError("unsupported accepted tool request")
        request = request_type(
            action_id=action_id,
            origin=origin,
            binding=binding,
            execution_scope=execution_scope,
            arguments=arguments,
            request_digest=accepted_tool_request_digest(
                execution_scope=execution_scope,
                action_id=action_id,
                tool_name=tool_name,
                arguments=arguments,
            ),
            todo_item=todo_item,
            **({"sandbox_policy": sandbox_policy} if isinstance(arguments, (BashArgs, LiteralTextEdit)) else {}),
        )
        if execution_scope.task_id != action_id or binding.operation_id != tool_name:
            raise PermissionError("accepted action identity does not match its scope")
        if (interval.call_id, interval.tool_name, interval.tool_binding) != (action_id, tool_name, binding):
            raise ConversationOperationConflict("工具接手记录与已接受请求不一致")

        def accept(latest):
            latest.require_tool_decision(origin, action_id)
            check_tool_binding(latest, request)
            previous = next(
                (
                    item
                    for item in latest.accepted_tool_requests
                    if item.action_id == action_id
                ),
                None,
            )
            if previous is not None:
                if (
                    previous.execution_scope != request.execution_scope
                    or previous.origin != request.origin
                    or previous.tool_name != request.tool_name
                    or previous.arguments != request.arguments
                    or previous.request_digest != request.request_digest
                    or previous.binding != request.binding
                    or previous.todo_item != request.todo_item
                    or _sandbox_policy(previous) != _sandbox_policy(request)
                ):
                    raise ConversationOperationConflict(
                        "action_id is already bound to a different accepted request"
                    )
                return latest
            if tool_name in {"retrieval_experiment", "bash"} and (
                (latest.deployment_digest if tool_name == "retrieval_experiment"
                 else latest.bash_profile_digest) is None
                or latest.run_deadline_at is None
                or latest.max_execution_seconds is None
            ):
                raise PermissionError(
                    "当前运行没有绑定获准的执行配置、截止和额度"
                )
            accepted = request
            if isinstance(request, AcceptedBashToolRequest):
                workspace_files = bash_workspace_files(latest, self._journal, input_scope=bash_input_scope)
                accepted = request.model_copy(update={"workspace_files": workspace_files})
            return latest.model_copy(
                update={
                    "revision": latest.revision + 1,
                    "accepted_tool_requests": (*latest.accepted_tool_requests, accepted),
                    "model_decisions": latest.decisions_with_tool_intervals(origin, (interval,)),
                }
            )

        updated = self._journal.update(execution_scope, accept)
        return next(
            item
            for item in updated.accepted_tool_requests
            if item.action_id == action_id
        )


def check_tool_binding(
    trace: InteractionTrace, request: AcceptedToolRequest,
) -> None:
    if trace.execution_restrictions:
        raise PermissionError("当前轮次的执行限制禁止此操作")



def accepted_tool_request(
    trace: InteractionTrace, scope: ExecutionScope, action_id: str, request_digest: str | None = None,
) -> AcceptedToolRequest:
    accepted = next(
        (
            item
            for item in trace.accepted_tool_requests
            if item.action_id == action_id
        ),
        None,
    )
    if (
        accepted is None
        or accepted.execution_scope != scope
        or scope.task_id != action_id
        or request_digest is not None
        and accepted.request_digest != request_digest
    ):
        raise PermissionError(
            "tool request has not been accepted in this exact scope"
        )
    expected = accepted_tool_request_digest(
        execution_scope=scope,
        action_id=action_id,
        tool_name=accepted.tool_name,
        arguments=accepted.arguments,
    )
    if expected != accepted.request_digest:
        raise PermissionError("accepted tool request digest is inconsistent")
    if trace.dispatch_cancelled(action_id, accepted.request_digest):
        raise PermissionError("该工具调用已在首次派发前取消")
    return accepted


def validate_accepted_tool_requests(previous: InteractionTrace, trace: InteractionTrace) -> None:
    for accepted in previous.accepted_tool_requests:
        current = next(
            (
                item
                for item in trace.accepted_tool_requests
                if item.action_id == accepted.action_id
            ),
            None,
        )
        if current is None or (
            current.execution_scope != accepted.execution_scope
            or current.origin != accepted.origin
            or current.tool_name != accepted.tool_name
            or current.arguments != accepted.arguments
            or current.request_digest != accepted.request_digest
            or current.binding != accepted.binding
            or current.todo_item != accepted.todo_item
            or _sandbox_policy(current) != _sandbox_policy(accepted)
        ):
            raise ConversationOperationConflict(
                "accepted tool request is immutable"
            )
        if isinstance(accepted, AcceptedWorkspaceEditToolRequest) and (
            not isinstance(current, AcceptedWorkspaceEditToolRequest)
            or accepted.command is not None and current.command != accepted.command
            or accepted.receipt is not None and current.receipt != accepted.receipt
            or accepted.failure is not None and current.failure != accepted.failure
        ):
            raise ConversationOperationConflict("工作区编辑的命令和回执不可改写。")


def _sandbox_policy(request: AcceptedToolRequest) -> EffectiveSandboxPolicy | None:
    return request.sandbox_policy if isinstance(request, (AcceptedBashToolRequest, AcceptedWorkspaceEditToolRequest)) else None
