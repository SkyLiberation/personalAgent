"""Atomic admission and identity checks shared by durable conversation tools."""

from collections.abc import Callable

from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.models import (
    InteractionTrace,
    ToolCallInterval,
)
from personal_agent.application.conversation.ports import ConversationRevisionStore
from personal_agent.application.conversation.records import AcceptedToolRequest
from personal_agent.application.conversation.session_goal import reports_goal_status
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool_runtime import accepted_tool_request_digest


def turn_allows_tool(trace: InteractionTrace, name: str, *, read_only: bool, planning_safe: bool,
                     result_reader: bool = False) -> bool:
    restrictions = trace.execution_restrictions
    if trace.job_result is not None and (not result_reader or not read_only):
        return False
    report_goal_status = reports_goal_status(trace, name)
    return ("paused" not in restrictions and ("read_only" not in restrictions or read_only or report_goal_status)
            and ("plan_review" not in restrictions or planning_safe))


def _same_admission(left: AcceptedToolRequest, right: AcceptedToolRequest) -> bool:
    return (
        left.action_id == right.action_id and left.execution_scope == right.execution_scope
        and left.origin == right.origin and left.tool_name == right.tool_name
        and left.arguments == right.arguments and left.request_digest == right.request_digest
        and left.binding == right.binding and left.todo_item == right.todo_item
        and left.bound_policy == right.bound_policy
    )


def accept_tool_request(
    journal: ConversationRevisionStore,
    request: AcceptedToolRequest,
    interval: ToolCallInterval,
    freeze: Callable[[InteractionTrace, AcceptedToolRequest], AcceptedToolRequest],
) -> None:
    scope, action_id = request.execution_scope, request.action_id
    if scope.task_id != action_id or request.binding.operation_id != request.tool_name:
        raise PermissionError("accepted action identity does not match its scope")
    if (interval.call_id, interval.tool_name, interval.tool_binding) != (action_id, request.tool_name, request.binding):
        raise ConversationOperationConflict("工具接手记录与已接受请求不一致")

    def accept(latest: InteractionTrace) -> InteractionTrace:
        latest.require_tool_decision(request.origin, action_id)
        require_unrestricted_execution(latest)
        previous = latest.accepted_request(action_id)
        if previous is not None:
            if not _same_admission(previous, request):
                raise ConversationOperationConflict("action_id is already bound to a different accepted request")
            return latest
        accepted = freeze(latest, request)
        if not _same_admission(accepted, request):
            raise ConversationOperationConflict("冻结输入不得改变原调用")
        return latest.model_copy(update={
            "revision": latest.revision + 1,
            "accepted_tool_requests": (*latest.accepted_tool_requests, accepted),
            "model_decisions": (latest.model_decisions if request.origin.parent_call_id is not None
                                else latest.decisions_with_tool_intervals(request.origin, (interval,))),
        })

    journal.update(scope, accept)


def require_unrestricted_execution(trace: InteractionTrace) -> None:
    if trace.execution_restrictions:
        raise PermissionError("当前轮次的执行限制禁止此操作")


def accepted_tool_request(
    trace: InteractionTrace, scope: ExecutionScope, action_id: str, request_digest: str | None = None,
) -> AcceptedToolRequest:
    accepted = trace.accepted_request(action_id)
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
        current = trace.accepted_request(accepted.action_id)
        if current is None or not _same_admission(current, accepted):
            raise ConversationOperationConflict("accepted tool request is immutable")
        accepted.require_successor(current)
