"""Inbox message identity and targeting in the parent reservation transaction."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

from personal_agent.kernel.contracts.background import LocalMember
from personal_agent.kernel.contracts.scope import ExecutionScope, SessionId, TurnId

from .deferred_results import DeferredTurnState
from .session_inbox import submitted_turn_id


@dataclass(frozen=True, slots=True)
class TeamMessage:
    sender: LocalMember
    recipient: SessionId
    event_id: str
    text: str

    def target(self, state: DeferredTurnState, finished: Callable[[TurnId], bool]) -> TurnId | None:
        """None routes to activation admission, including replay of an idle send."""
        parent = self.sender.root
        if self.recipient == parent.session_id:
            return parent.turn_id
        work = [item for item in state.reservations if item.parent == parent and item.work.kind == "activation"]
        if any(item.work.id == self.event_id for item in work):
            return None
        for item in work:
            if item.child_ref == self.recipient and state.holds_capacity(item):
                turn = submitted_turn_id(parent.principal, self.recipient, item.work.id)
                if not finished(turn):
                    return turn
        return None


class TeamInbox(Protocol):
    def queue_team_message(self, message: TeamMessage) -> TurnId | None: ...
    def watch_step_input(
        self, scope: ExecutionScope, hint: Callable[[], None]
    ) -> AbstractContextManager[Callable[[], bool]]: ...
