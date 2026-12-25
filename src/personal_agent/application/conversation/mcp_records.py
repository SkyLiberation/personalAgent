"""Mcp operations on a single conversation revision."""

from personal_agent.kernel.contracts.scope import ExecutionScope

from .errors import ConversationOperationConflict
from .models import InteractionTrace, MCPWriteDispatch
from .ports import ConversationRevisionStore

MCP_WRITE_UNKNOWN_TEXT = 'This write reached dispatch and its remote outcome is unknown. Check the remote state first.'


def begin_mcp_write_dispatch(
    journal: ConversationRevisionStore, scope: ExecutionScope, dispatch: MCPWriteDispatch,
) -> bool:
    if scope.task_id != dispatch.action_id:
        raise ConversationOperationConflict("MCP write dispatch is bound to another action")
    registered = False

    def record(latest: InteractionTrace) -> InteractionTrace:
        nonlocal registered
        latest.require_tool_decision(dispatch.origin, dispatch.action_id)
        previous = latest.mcp_write_dispatches
        existing = next((item for item in previous if item.action_id == dispatch.action_id), None)
        if existing is not None:
            if existing != dispatch:
                raise ConversationOperationConflict("MCP write dispatch already has a different binding")
            return latest
        permitted = {"read_only"} if dispatch.read_only else set()
        if latest.execution_restrictions - permitted:
            raise PermissionError("当前轮次禁止执行此 MCP 操作")
        registered = True
        return latest.model_copy(update={
            "revision": latest.revision + 1,
            "mcp_write_dispatches": (*previous, dispatch),
        })

    journal.update(scope, record)
    return registered
