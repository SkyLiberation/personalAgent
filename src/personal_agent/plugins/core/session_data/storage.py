"""Deployment storage contract. Every fact in a transaction belongs to one snapshot."""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Literal, Protocol

from personal_agent.application.conversation.deferred_results import DeferredTurnState
from personal_agent.application.conversation.injected_context import (
    ContextDelivery,
    InjectedContext,
)
from personal_agent.application.conversation.models import (
    InteractionTrace,
    TurnSteeringRequest,
)
from personal_agent.application.conversation.observation.visible_messages import (
    MessageSlot,
)
from personal_agent.application.conversation.plan_mode import (
    PlanModeCommand,
    PlanModeSelection,
)
from personal_agent.application.conversation.session_events import TurnSubscriptions
from personal_agent.application.conversation.session_goal import GoalTransaction
from personal_agent.application.conversation.session_inbox import (
    PendingWebTurn,
    SessionInput,
    SessionInputReceipt,
)
from personal_agent.application.conversation.team_messaging import TeamMessage
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
    SessionId,
    TurnId,
)
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.plugins.llm.llm.session_model import SavedSessionModel

from .commits import GoalChange, InputChange, Scope, SessionAppend
from .identity import CreationSource, RequestId, SessionCreation, SessionHeader
from .journal import ReadonlySessionData

InteractionKind = Literal["question", "plan-review", "approval", "workspace-approval"]


@dataclass(frozen=True, slots=True)
class FollowupHead:
    sequence: int
    pending: PendingWebTurn
    plan_mode: bool


class RevisionFacts(Protocol):
    def header(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SessionHeader | None: ...

    def creation(self, principal: AuthenticatedPrincipal, source: CreationSource,
                 request_id: RequestId) -> SessionCreation | None: ...

    def insert_session(self, creation: SessionCreation) -> None: ...

    def session(self, scope: Scope) -> SessionAppend: ...

    def head_seq(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> int: ...

    def require_session(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None: ...

    def latest(self, turn_id: TurnId) -> InteractionTrace | None: ...

    def tail(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> InteractionTrace | None: ...

    def newest_first(self, scope: Scope) -> Iterator[InteractionTrace]: ...

    def number(self, turn_id: TurnId) -> int: ...

    def published(self, trace: InteractionTrace) -> tuple[MessageSlot, ...]: ...

    def insert_revision(self, trace: InteractionTrace, previous: InteractionTrace | None) -> None: ...

    def set_interaction(self, turn_id: TurnId, kind: InteractionKind | None) -> None: ...

    def set_model_work(self, turn_id: TurnId, ready_at: float | None) -> None: ...

    def finish(self, scope: ExecutionScope) -> None: ...

    def goal(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> GoalTransaction: ...

    def insert_goal_round(self, trace: InteractionTrace) -> GoalChange: ...

    def deferred_state(self, turn_id: TurnId) -> DeferredTurnState | None: ...

    def is_result_turn_open(self, turn_id: TurnId) -> bool: ...

    def save_deferred(self, turn_id: TurnId, state: DeferredTurnState, ready_at: float | None) -> None: ...

    def due(self, now: float, scope: Scope | None) -> Iterator[tuple[TurnId, DeferredTurnState]]: ...

    def reservations(self, output_path: str) -> Iterator[tuple[TurnId, DeferredTurnState]]: ...


class StepFacts(Protocol):
    def model(self, scope: Scope) -> SavedSessionModel: ...

    def save_model(self, scope: Scope, choice: SavedSessionModel) -> None: ...

    def queued_plan(self, scope: Scope) -> PlanModeSelection | None: ...

    def replay_plan(self, scope: Scope, command: PlanModeCommand) -> PlanModeSelection | None: ...

    def record_plan(self, scope: Scope, command: PlanModeCommand, selection: PlanModeSelection) -> None: ...

    def settle_plan(self, scope: Scope, selection: PlanModeSelection) -> None: ...

    def ready_plans(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]: ...


class InputFacts(Protocol):
    def followup(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> FollowupHead | None: ...

    def waiting_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]: ...

    def bound(self, turn_id: TurnId) -> bool: ...

    def bind(self, sequence: int, turn_id: TurnId) -> InputChange: ...

    def steers(self, turn_id: TurnId) -> tuple[TurnSteeringRequest, ...]: ...

    def finish_steers(self, trace: InteractionTrace, previous: InteractionTrace | None) -> tuple[InputChange, ...]: ...

    def receipt(self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str,
                *, replay: SessionInput | None = None) -> SessionInputReceipt | None: ...

    def enqueue(self, principal: AuthenticatedPrincipal, session_id: SessionId, item: SessionInput,
                binding: AgentPreset) -> tuple[InputChange, SessionInputReceipt]: ...

    def withdraw(self, sequence: int, session_id: SessionId) -> tuple[InputChange, SessionInputReceipt]: ...

    def reject(self, principal: AuthenticatedPrincipal, session_id: SessionId,
               request_id: str, reason: str) -> InputChange | None: ...


class ContextFacts(Protocol):
    def team_pending(self, turn_id: TurnId) -> bool: ...

    def prior_target(self, message: TeamMessage) -> TurnId | None: ...

    def submit_context(self, scope: Scope, fact: InjectedContext, *, closed: bool) -> ContextDelivery: ...

    def pending_context(self, trace: InteractionTrace, *, targeted: bool, general: bool) -> tuple[InjectedContext, ...]: ...

    def bind_context(self, trace: InteractionTrace, step: int, facts: tuple[InjectedContext, ...]) -> None: ...


class SessionFacts(RevisionFacts, InputFacts, StepFacts, ContextFacts, Protocol):
    """A single commit boundary shared by all affected operations."""


class SessionStorage(Protocol):
    @property
    def readonly(self) -> ReadonlySessionData: ...

    @property
    def subscriptions(self) -> TurnSubscriptions: ...

    def open_writer(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> AbstractContextManager[None]: ...

    def exclusive_run(self, run_ref: str) -> AbstractContextManager[None]: ...

    def transaction(self, *, write: bool, scope: Scope | None = None,
                    guards: tuple[str, ...] = ()) -> AbstractContextManager[SessionFacts]: ...

    def ready_model_retry_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]: ...

    def waiting_interaction_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId, InteractionKind], ...]: ...


class SessionSignals(Protocol):
    def subscribe(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                  hint: Callable[[], None]) -> AbstractContextManager[None]: ...

    def notify(self, scope: Scope) -> None: ...
