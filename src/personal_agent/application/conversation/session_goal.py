"""The current goal of one authenticated conversation and its automatic rounds."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from threading import RLock
from typing import TYPE_CHECKING, Annotated, Literal, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId, TurnId
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS


if TYPE_CHECKING:
    from .models import InteractionTrace


GOAL_UPDATE = "update_goal"
DEFAULT_GOAL_ROUNDS = 256
MIN_BLOCKED_ROUNDS = 3
Positive = Annotated[int, Field(strict=True, ge=1, le=2**53 - 1)]
GoalText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
GoalPhase = Literal["active", "paused", "blocked", "complete"]
GoalAction = Literal["edit", "pause", "resume", "complete", "blocked"]
GoalScope = tuple[AuthenticatedPrincipal, SessionId]


def is_goal_command(text: str) -> bool:
    parts = text.split(maxsplit=1)
    return bool(parts and parts[0].lower() == "/goal")


class SessionGoalError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class _GoalModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class GoalRef(_GoalModel):
    goal_id: Annotated[str, Field(min_length=1)]
    revision: Positive


class GoalRoundSource(GoalRef):
    """Frozen by the host when an automatic turn is admitted."""

    round_number: Positive
    objective: GoalText
    max_goal_rounds: Positive


class GoalBlockReason(_GoalModel):
    code: Literal["model-reported", "round-limit"]
    message: GoalText


class SessionGoal(_GoalModel):
    id: Annotated[str, Field(min_length=1)]
    revision: Positive
    objective: GoalText
    phase: GoalPhase
    rounds_started: Annotated[int, Field(strict=True, ge=0, alias="roundsStarted")]
    max_goal_rounds: Annotated[Positive, Field(alias="maxGoalRounds")]
    blocked_reason: GoalBlockReason | None = Field(default=None, alias="blockedReason")

    @property
    def ref(self) -> GoalRef:
        return GoalRef(goal_id=self.id, revision=self.revision)

    def round_source(self, number: int) -> GoalRoundSource:
        return GoalRoundSource(goal_id=self.id, revision=self.revision, round_number=number,
                               objective=self.objective, max_goal_rounds=self.max_goal_rounds)

    @model_validator(mode="after")
    def current_state_is_consistent(self) -> SessionGoal:
        if self.rounds_started > self.max_goal_rounds or (self.phase == "blocked") != (self.blocked_reason is not None):
            raise ValueError("Invalid persisted goal phase or round count")
        return self


class SessionGoalView(_GoalModel):
    goal: SessionGoal | None = None
    activation: Literal["armed", "disarmed"] | None = None

    def tool_value(self) -> dict:
        return self.model_dump(mode="json", by_alias=True, exclude_none=True) if self.goal else {"goal": None}


class ReadGoal(_GoalModel):
    pass


class CreateGoal(_GoalModel):
    objective: GoalText
    max_goal_rounds: Positive = DEFAULT_GOAL_ROUNDS


class UpdateGoal(GoalRef):
    action: GoalAction
    objective: GoalText | None = None
    max_goal_rounds: Positive | None = None
    blocked_reason: GoalText | None = None

    @model_validator(mode="after")
    def fields_belong_to_action(self) -> UpdateGoal:
        if (self.objective is not None or self.max_goal_rounds is not None) != (self.action == "edit"):
            raise ValueError("An edit requires a replacement objective or round limit")
        if (self.blocked_reason is not None) != (self.action == "blocked"):
            raise ValueError("A blocked update requires its concrete reason")
        return self


@dataclass(frozen=True, slots=True)
class GoalToolCall:
    turn_id: TurnId
    action_id: str
    invocation_id: str
    digest: str


class GoalTransaction(Protocol):
    recorded_view: SessionGoalView | None

    def current(self) -> SessionGoal | None: ...
    def direct_user_turn(self, turn_id: TurnId) -> bool: ...
    def definition_turn(self, goal_id: str) -> TurnId | None: ...
    def creation_turn(self, goal_id: str) -> TurnId | None: ...
    def creation_command(self, goal_id: str) -> str | None: ...
    def replay(self, call: GoalToolCall) -> SessionGoalView | None: ...
    def record(self, view: SessionGoalView, operation: str, call: GoalToolCall | None,
               *, creation_command: str | None = None) -> None: ...
    def admitted_turn(self, source: GoalRoundSource) -> TurnId | None: ...
    def terminal_turn(self) -> TurnId | None: ...


class SessionGoalStore(Protocol):
    def transaction(self, scope: GoalScope, *, write: bool) -> AbstractContextManager[GoalTransaction]: ...


class SessionGoalService:
    def __init__(self, store: SessionGoalStore, *, prompts: PromptCatalog = DEFAULT_PROMPTS):
        self._store = store
        self._prompts = prompts
        self._lock = RLock()
        # A ref ceases to confer local activation as soon as another writer changes its revision.
        self._armed: dict[GoalScope, GoalRef] = {}

    def _view(self, scope: GoalScope, goal: SessionGoal | None) -> SessionGoalView:
        if goal is None:
            return SessionGoalView()
        return SessionGoalView(goal=goal, activation="armed" if self._armed.get(scope) == goal.ref else "disarmed")

    def get(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SessionGoalView:
        scope = (principal, session_id)
        with self._lock, self._store.transaction(scope, write=False) as tx:
            return self._view(scope, tx.current())

    def armed_sessions(self) -> tuple[GoalScope, ...]:
        with self._lock:
            return tuple(self._armed)

    def creation_turn(self, principal: AuthenticatedPrincipal, session_id: SessionId, goal_id: str) -> TurnId | None:
        with self._store.transaction((principal, session_id), write=False) as tx:
            return tx.creation_turn(goal_id)

    def definition_turn(self, principal: AuthenticatedPrincipal, session_id: SessionId, goal_id: str) -> TurnId | None:
        with self._store.transaction((principal, session_id), write=False) as tx:
            turn_id = tx.definition_turn(goal_id)
            return turn_id if turn_id is not None and tx.direct_user_turn(turn_id) else None

    def creation_command(self, principal: AuthenticatedPrincipal, session_id: SessionId, goal_id: str) -> str | None:
        with self._store.transaction((principal, session_id), write=False) as tx:
            return tx.creation_command(goal_id)

    @contextmanager
    def _write(self, scope: GoalScope) -> Iterator[GoalTransaction]:
        """Publish activation only after the durable change commits."""
        with self._lock:
            with self._store.transaction(scope, write=True) as tx:
                yield tx
                view = tx.recorded_view
            if view is not None:
                if view.goal and view.activation == "armed":
                    self._armed[scope] = view.goal.ref
                else:
                    self._armed.pop(scope, None)

    def next_round(self, principal: AuthenticatedPrincipal, session_id: SessionId, *,
                   job_origin_turn: TurnId | None = None) -> GoalRoundSource | None:
        scope = (principal, session_id)
        with self._write(scope) as tx:
            view = self._view(scope, tx.current())
            goal = view.goal
            if not goal or goal.phase != "active" or view.activation != "armed":
                self._armed.pop(scope, None)
                return None
            if job_origin_turn is not None and tx.definition_turn(goal.id) != job_origin_turn:
                return None
            if goal.rounds_started < goal.max_goal_rounds:
                return goal.round_source(goal.rounds_started + 1)
            reason = GoalBlockReason(code="round-limit", message=self._prompts.render(
                "conversation.goal.round_limit", limit=goal.max_goal_rounds))
            updated = goal.model_copy(update={"revision": goal.revision + 1, "phase": "blocked", "blocked_reason": reason})
            tx.record(SessionGoalView(goal=updated, activation="disarmed"), "round-limit", None)
            return None

    def round_is_current(self, principal: AuthenticatedPrincipal, session_id: SessionId, source: GoalRoundSource) -> bool:
        view = self.get(principal, session_id)
        goal = view.goal
        return bool(goal and goal.phase == "active" and view.activation == "armed" and goal.rounds_started
                    and goal.round_source(goal.rounds_started) == source)

    def wrapup_allowed(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                       source: GoalRoundSource, turn_id: TurnId) -> bool:
        with self._store.transaction((principal, session_id), write=False) as tx:
            goal = tx.current()
            return bool(goal and goal.id == source.goal_id and goal.revision == source.revision + 1
                        and goal.phase in ("complete", "blocked") and tx.terminal_turn() == turn_id
                        and tx.admitted_turn(source) == turn_id)

    def model_call(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                   request: ReadGoal | CreateGoal | UpdateGoal, *, call: GoalToolCall,
                   source: GoalRoundSource | None) -> SessionGoalView:
        if isinstance(request, ReadGoal):
            return self.get(principal, session_id)
        scope = (principal, session_id)
        with self._write(scope) as tx:
            if (prior := tx.replay(call)) is not None:
                return prior
            current = self._view(scope, tx.current())
            if source is None:
                if not tx.direct_user_turn(call.turn_id):
                    raise SessionGoalError("GOAL_TOOL_AUTHORITY_REQUIRED")
            else:
                goal = current.goal
                if (not isinstance(request, UpdateGoal) or request.action not in ("complete", "blocked")
                        or not goal or current.activation != "armed" or goal.phase != "active" or not goal.rounds_started
                        or goal.round_source(goal.rounds_started) != source or tx.admitted_turn(source) != call.turn_id):
                    raise SessionGoalError("GOAL_TOOL_AUTHORITY_REQUIRED")
                if request.action == "blocked" and goal.rounds_started < MIN_BLOCKED_ROUNDS:
                    raise SessionGoalError("GOAL_TOOL_BLOCK_THRESHOLD")
            return self._apply(tx, current, request, call=call)

    def command(self, principal: AuthenticatedPrincipal, session_id: SessionId, text: str) -> SessionGoalView:
        parts = text.strip().split(maxsplit=1)
        if not parts or parts[0].lower() != "/goal":
            raise SessionGoalError("GOAL_COMMAND_INVALID")
        if len(parts) == 1:
            return self.get(principal, session_id)
        argument = parts[1]
        verb, *rest = argument.split(maxsplit=1)
        verb = verb.lower()
        scope = (principal, session_id)
        with self._write(scope) as tx:
            current = self._view(scope, tx.current())
            goal = current.goal
            if verb == "edit" and not rest:
                raise SessionGoalError("GOAL_INVALID_EDIT")
            if verb == "clear" and not rest:
                if goal:
                    tx.record(SessionGoalView(), "clear", None)
                return SessionGoalView()
            if verb == "edit" or (verb in ("pause", "resume") and not rest):
                if goal is None:
                    raise SessionGoalError("GOAL_NOT_FOUND")
                if verb == "edit" and goal.phase == "complete":
                    request = CreateGoal(objective=rest[0])
                else:
                    request = UpdateGoal(goal_id=goal.id, revision=goal.revision, action=verb,
                                         objective=rest[0] if rest else None)
            else:
                request = CreateGoal(objective=argument)
            return self._apply(tx, current, request, call=None, command=text)

    @staticmethod
    def _apply(tx: GoalTransaction, current: SessionGoalView, request: CreateGoal | UpdateGoal,
               *, call: GoalToolCall | None, command: str | None = None) -> SessionGoalView:
        goal = current.goal
        if isinstance(request, CreateGoal):
            if goal and goal.phase != "complete":
                raise SessionGoalError("GOAL_ALREADY_EXISTS")
            new = SessionGoal(id=f"goal-{uuid4()}", revision=1, objective=request.objective, phase="active",
                              rounds_started=0, max_goal_rounds=request.max_goal_rounds)
            view = SessionGoalView(goal=new, activation="armed")
            tx.record(view, "create", call, creation_command=command)
            return view
        if goal is None:
            raise SessionGoalError("GOAL_NOT_FOUND")
        if request.goal_id != goal.id or request.revision != goal.revision:
            raise SessionGoalError("GOAL_STALE_REVISION")
        action = request.action
        activation = current.activation
        if action == "edit":
            if request.max_goal_rounds is not None and request.max_goal_rounds < goal.rounds_started:
                raise SessionGoalError("GOAL_INVALID_MAX_ROUNDS")
            changes = request.model_dump(exclude_none=True, include={"objective", "max_goal_rounds"})
        else:
            if ((action in ("pause", "blocked") and goal.phase != "active") or goal.phase == "complete"
                    or (action == "resume" and (activation == "armed" or goal.rounds_started >= goal.max_goal_rounds))):
                raise SessionGoalError("GOAL_INVALID_TRANSITION")
            if call is not None and action == "resume" and goal.phase == "paused":
                raise SessionGoalError("GOAL_TOOL_RESUME_PAUSED")
            phase = {"pause": "paused", "resume": "active", "complete": "complete", "blocked": "blocked"}[action]
            reason = GoalBlockReason(code="model-reported", message=request.blocked_reason) if action == "blocked" else None
            changes = {"phase": phase, "blocked_reason": reason}
            activation = "armed" if phase == "active" else "disarmed"
        view = SessionGoalView(goal=goal.model_copy(update={"revision": goal.revision + 1, **changes}), activation=activation)
        tx.record(view, action, call)
        return view


@dataclass(frozen=True, slots=True)
class GoalRoundPolicy:
    """Recheck the same round ownership at step, request, tool and delivery boundaries."""

    goals: SessionGoalService | None

    @staticmethod
    def reports_status(trace: InteractionTrace, name: str) -> bool:
        # Only the Goal service may commit a terminal status or replay its original receipt.
        return trace.goal_round is not None and name == GOAL_UPDATE

    @classmethod
    def allows_dispatch(cls, trace: InteractionTrace, name: str,
                        gate: Literal["active", "wrapup", "superseded"]) -> bool:
        return gate == "active" or (gate == "wrapup" and cls.reports_status(trace, name))

    def __call__(self, trace: InteractionTrace) -> Literal["active", "wrapup", "superseded"]:
        source = trace.goal_round
        if source is None:
            return "active"
        if self.goals is None or trace.source_platform != "web":
            return "superseded"
        if self.goals.round_is_current(trace.principal, trace.session_id, source):
            return "active"
        if self.goals.wrapup_allowed(trace.principal, trace.session_id, source, trace.turn_id):
            return "wrapup"
        return "superseded"
