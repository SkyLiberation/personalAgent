"""Goal transactions share the selected session log and public commit."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from personal_agent.application.conversation.session_goal import (
    GoalRoundSource,
    GoalScope,
    GoalToolCall,
    SessionGoal,
    SessionGoalError,
    SessionGoalView,
)
from personal_agent.kernel.contracts.scope import TurnId
from personal_agent.plugins.core.session_data.commits import (
    GoalChange,
    SessionAppend,
    scope_key,
)

from .events import Frame, GoalEntry, SessionView

if TYPE_CHECKING:
    from .persistence import PersistedSessions


class GoalFacts:
    def __init__(self, view: SessionView, frame: Frame | None = None, session: SessionAppend | None = None):
        self.view = view
        self._frame = frame
        self._session = session
        self.recorded_view: SessionGoalView | None = None

    def current(self) -> SessionGoal | None:
        if not self.view.goals:
            return None
        goal = self.view.goals[-1].view.goal
        if goal is None:
            return None
        count = max(
            (
                source.round_number
                for t in self.view.turns.values()
                if (source := t.initial.goal_round) and source.goal_id == goal.id
            ),
            default=0,
        )
        return goal.model_copy(update={"rounds_started": count})

    def replay(self, call: GoalToolCall) -> SessionGoalView | None:
        for entry in self.view.goals:
            prior = entry.call
            if prior and (prior.turn_id, prior.action_id) == (call.turn_id, call.action_id):
                if prior != call:
                    raise SessionGoalError("GOAL_TOOL_CALL_CONFLICT")
                return entry.view
        return None

    def direct_user_turn(self, turn_id: TurnId) -> bool:
        turn = self.view.turns.get(turn_id)
        return turn is not None and turn.initial.messages[-1].role == "user"

    def _definition(self, goal_id: str, *, edits: bool = False) -> GoalEntry | None:
        return next(
            (
                e
                for e in reversed(self.view.goals)
                if e.view.goal
                and e.view.goal.id == goal_id
                and (e.operation == "create" or (edits and e.operation == "edit"))
            ),
            None,
        )

    def definition_turn(self, goal_id: str) -> TurnId | None:
        entry = self._definition(goal_id, edits=True)
        return entry.call.turn_id if entry and entry.call else None

    def creation_turn(self, goal_id: str) -> TurnId | None:
        entry = self._definition(goal_id)
        return entry.call.turn_id if entry and entry.call else None

    def creation_command(self, goal_id: str) -> str | None:
        entry = self._definition(goal_id)
        return entry.creation_command if entry else None

    def record(
        self, view: SessionGoalView, operation: str, call: GoalToolCall | None, *, creation_command: str | None = None
    ) -> None:
        if self._frame is None or self._session is None:
            raise RuntimeError("写入 Goal 需要会话写事务")
        if call and call.turn_id not in self.view.turns:
            raise SessionGoalError("GOAL_TOOL_AUTHORITY_REQUIRED")
        if call and self.replay(call) is not None:
            raise SessionGoalError("GOAL_TOOL_CALL_CONFLICT")
        self._frame.goals.append(
            GoalEntry(view=view, operation=operation, call=call, creation_command=creation_command)
        )
        self._session.append(
            GoalChange(
                version=len(self.view.goals) + len(self._frame.goals),
                rounds_started=view.goal.rounds_started if view.goal else 0,
                operation=operation,
            )
        )
        self.recorded_view = view

    def admitted_turn(self, source: GoalRoundSource) -> TurnId | None:
        return next(
            (
                key
                for key, turn in self.view.turns.items()
                if (r := turn.initial.goal_round)
                and (r.goal_id, r.revision, r.round_number) == (source.goal_id, source.revision, source.round_number)
            ),
            None,
        )

    def terminal_turn(self) -> TurnId | None:
        entry = self.view.goals[-1] if self.view.goals else None
        return entry.call.turn_id if entry and entry.call and entry.operation in ("complete", "blocked") else None


class SessionGoals:
    def __init__(self, storage: "PersistedSessions") -> None:
        self._storage = storage

    @contextmanager
    def transaction(self, scope: GoalScope, *, write: bool) -> Iterator[GoalFacts]:
        key = scope_key(*scope)
        with self._storage.transaction(write=write, scope=key) as tx:
            yield GoalFacts(tx.view, tx.frame if write else None, tx.session(key) if write else None)
