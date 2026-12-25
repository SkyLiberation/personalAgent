"""Authenticated decisions shared by the two command owners."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from .errors import ConversationOperationConflict, ConversationOperationNotFound

if TYPE_CHECKING:
    from .models import InteractionTrace
    from .mcp_approvals import MCPApprovalOperation
    from .workspace_changes import WorkspaceChangeOperation

    ApprovalOperation = MCPApprovalOperation | WorkspaceChangeOperation

ApprovalDenial = Literal["rejected", "cancelled", "unavailable"]
ApprovalOutcome = Literal["allowed-once"] | ApprovalDenial


class ApprovalService(Protocol):
    """An answerer can refuse a request, never manufacture dispatch authority."""

    def policy(self, trace: InteractionTrace, available: Callable[[InteractionTrace], bool]) -> ApprovalDenial | None: ...

    def wait(self, operation: ApprovalOperation, deadline: float,
             available: Callable[[InteractionTrace], bool]) -> ApprovalOutcome: ...


ApprovalDecision = Literal["approve", "reject"]
ApprovalClosure = Literal["expired", "channel_unavailable", "cancelled"]
CommandDigest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class ApprovalDecisionReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    request_id: str
    command_digest: CommandDigest
    decision: ApprovalDecision


def apply_approval_decision(trace: InteractionTrace, reply: ApprovalDecisionReceipt) -> InteractionTrace:
    """Select an existing owner by its original call identity, and commit the first decision."""
    for field, records in (("mcp_approvals", trace.mcp_approvals), ("workspace_changes", trace.workspace_changes)):
        for index, operation in enumerate(records):
            if operation.command.scope.task_id != reply.request_id:
                continue
            if operation.command.digest != reply.command_digest:
                raise ConversationOperationConflict("命令摘要与原审批请求不符")
            if operation.decision == reply.decision:
                return trace
            if not operation.pending_approval or trace.final_message is not None:
                raise ConversationOperationConflict("原审批请求已有决定或已关闭")
            decided = operation.decide(reply.decision)
            return trace.model_copy(update={
                "revision": trace.revision + 1, field: (*records[:index], decided, *records[index + 1:]),
            })
    raise ConversationOperationNotFound("审批请求不存在")


def close_approval(trace: InteractionTrace, operation: ApprovalOperation, reason: ApprovalClosure) -> InteractionTrace:
    """Close the outstanding vote without granting anything or replaying a caller."""
    from .mcp_approvals import MCPApprovalOperation
    from .workspace_changes import WorkspaceChangeReceipt

    if trace.pending_approval != operation:
        raise ConversationOperationConflict("原审批请求已变化")
    if isinstance(operation, MCPApprovalOperation):
        closed = operation.model_copy(update={"closed_reason": reason})
        changes = {"mcp_approvals": tuple(closed if x == operation else x for x in trace.mcp_approvals)}
    else:
        receipt = WorkspaceChangeReceipt(command_digest=operation.command.digest, status="blocked", outcomes=())
        closed = operation.model_copy(update={"closed_reason": reason, "receipt": receipt})
        changes = {"workspace_changes": tuple(closed if x == operation else x for x in trace.workspace_changes)}
    return trace.model_copy(update={"revision": trace.revision + 1, **changes})
