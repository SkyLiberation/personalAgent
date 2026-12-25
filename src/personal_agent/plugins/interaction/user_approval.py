"""Resolve one scoped approval against the authenticated session journal."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from threading import Event
from time import perf_counter
from typing import Literal

from pydantic import BaseModel, ConfigDict

from personal_agent.application.conversation.approvals import ApprovalDenial, ApprovalOutcome, ApprovalService, close_approval
from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.execution_time import deadline_elapsed
from personal_agent.application.conversation.mcp_approvals import MCPApprovalOperation
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.workspace_changes import WorkspaceChangeOperation
from personal_agent.orchestration.plugin_api import Plugin
from personal_agent.plugins.core.session_data.journal import SessionData, TurnJournal
from personal_agent.plugins.core.session_data.storage import SessionSignals


class ApprovalConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    policy: Literal["ask", "never"] = "ask"


@dataclass(frozen=True, slots=True)
class UserApproval:
    config: ApprovalConfig
    journal: SessionData
    turns: TurnJournal
    signals: SessionSignals

    def policy(self, trace: InteractionTrace, available: Callable[[InteractionTrace], bool]) -> ApprovalDenial | None:
        if self.config.policy == "never":
            return "rejected"
        if deadline_elapsed(trace.run_deadline_at) or trace.failure or trace.final_message:
            return "cancelled"
        return None if available(trace) else "unavailable"

    def wait(self, operation: MCPApprovalOperation | WorkspaceChangeOperation, deadline: float,
             available: Callable[[InteractionTrace], bool]) -> ApprovalOutcome:
        """A live program can wait, but only a journal decision can authorize it."""
        scope = operation.command.scope
        changed = Event()

        def publish(trace: InteractionTrace) -> InteractionTrace:
            if trace.awaiting_approval or self.policy(trace, available) or perf_counter() >= deadline:
                raise ConversationOperationConflict("审批渠道不可用或程序已过期")
            return operation.project(trace).model_copy(update={"revision": trace.revision + 1})

        with self.signals.subscribe(scope.principal, scope.session_id, changed.set):
            self.journal.update(scope, publish)
            while True:
                changed.clear()
                trace = self.journal.get(scope.turn_id)
                records = trace.mcp_approvals if isinstance(operation, MCPApprovalOperation) else trace.workspace_changes
                current = next(item for item in records if item.request_id == operation.request_id)
                if current.command != operation.command or current.origin != operation.origin:
                    raise ConversationOperationConflict("审批期间原操作已改变")
                remaining = deadline - perf_counter()
                stop = self.policy(trace, available) if remaining > 0 else "cancelled"
                if not current.pending_approval:
                    if stop or current.closed_reason:
                        return stop or "cancelled"
                    return "allowed-once" if current.decision == "approve" else "rejected"
                if stop:
                    # Serialize expiry with a simultaneous Web vote. Neither can revive the program.
                    with self.turns.turn(scope.turn_id, write=True) as turn:
                        if turn.trace.pending_approval == operation:
                            turn.trace = close_approval(turn.trace, operation,
                                                        "expired" if stop == "cancelled" else "channel_unavailable")
                    return stop
                # Session notifications are hints. A different process may have written the reply.
                changed.wait(min(remaining, 1.0))


def approval(config: ApprovalConfig, journal: SessionData, turns: TurnJournal, signals: SessionSignals) -> ApprovalService:
    return UserApproval(config, journal, turns, signals)


PLUGIN = Plugin(services=(approval,), config=ApprovalConfig)
