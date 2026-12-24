"""Typed operations over an immutable session prefix and one pending append."""

from collections.abc import Iterator
from time import time_ns

from personal_agent.application.conversation.deferred_results import DeferredTurnState
from personal_agent.application.conversation.errors import (
    ConversationOperationConflict,
    ConversationOperationNotFound,
)
from personal_agent.application.conversation.injected_context import (
    TEAM_PRODUCER,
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
from personal_agent.application.conversation.team_messaging import TeamMessage
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
    SessionId,
    TurnId,
)
from personal_agent.plugins.core.session_data.commits import (
    CommitBatch,
    GoalChange,
    Scope,
    SessionAppend,
    scope_key,
)
from personal_agent.plugins.core.session_data.identity import (
    CreationSource,
    RequestId,
    SessionCreation,
    SessionHeader,
)
from personal_agent.plugins.core.session_data.storage import (
    InteractionKind,
)
from personal_agent.plugins.llm.llm.session_model import SavedSessionModel

from . import context_inbox, inbox, turn_messages
from .events import DeferredEntry, Frame, PlanEntry, SessionView
from .goal import GoalFacts
from .reader import SessionReader
from .revision import difference


class SessionTransaction(inbox.InputWrites):
    """Pin each view on first read. All mutations target one previously leased session."""

    def __init__(self, reader: SessionReader, scope: Scope | None, *, write: bool) -> None:
        self.reader = reader
        view = reader.logs.view(scope) if scope else None
        super().__init__(
            view, Frame(scope=scope, position=view.position + 1, recorded_ns=time_ns()) if view and write else None
        )
        self._views = {scope: view} if view else {}
        self.live: dict[TurnId, InteractionTrace] = {}
        self.finished: set[ExecutionScope] = set()
        self.batch = CommitBatch(write=write)

    def _read(self, scope: Scope) -> SessionView:
        if scope not in self._views:
            self._views[scope] = self.reader.logs.view(scope)
        return self._views[scope]

    def _all(self) -> Iterator[SessionView]:
        for view in self.reader.logs.scan():
            yield self._views.setdefault(view.scope, view)

    def _owner(self, turn_id: TurnId) -> SessionView | None:
        if self._view and (turn_id in self.view.turns or turn_id in self.live):
            return self.view
        scope = self.reader.logs.owner(turn_id)
        return self._read(scope) if scope else None

    def session(self, scope: Scope) -> SessionAppend:
        if scope != self.frame.scope:
            raise ConversationOperationConflict("不能写入另一个会话")
        return self.batch.session(scope)

    def header(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SessionHeader | None:
        creation = self._read(scope_key(principal, session_id)).creation
        return creation.header if creation else None

    def creation(
        self, principal: AuthenticatedPrincipal, source: CreationSource, request_id: RequestId
    ) -> SessionCreation | None:
        return next(
            (
                v.creation
                for v in self._all()
                if v.principal == principal
                and v.creation
                and (v.creation.source, v.creation.request_id) == (source, request_id)
            ),
            None,
        )

    def insert_session(self, creation: SessionCreation) -> None:
        self.frame.creation = creation

    def head_seq(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> int:
        return len(self._read(scope_key(principal, session_id)).commits)

    def require_session(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None:
        if not self.header(principal, session_id):
            raise ConversationOperationNotFound("会话不存在")

    def latest(self, turn_id: TurnId) -> InteractionTrace | None:
        if turn_id in self.live:
            return self.live[turn_id]
        view = self._owner(turn_id)
        return view.latest(turn_id) if view else None

    def tail(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> InteractionTrace | None:
        view = self._read(scope_key(principal, session_id))
        if view is self._view and self._frame and self.frame.starts:
            return self.frame.starts[-1]
        tail = next(reversed(view.turns), None)
        return self.latest(tail) if tail else None

    def newest_first(self, scope: Scope) -> Iterator[InteractionTrace]:
        for turn in reversed(self._read(scope).turns.values()):
            yield turn.latest

    def number(self, turn_id: TurnId) -> int:
        keys = (*self.view.turns, *(t.turn_id for t in self.frame.starts))
        return keys.index(turn_id) + 1

    def published(self, trace: InteractionTrace) -> tuple[MessageSlot, ...]:
        return tuple(entry.reference for entry in turn_messages.references(self.view, trace.turn_id))

    def insert_revision(self, trace: InteractionTrace, previous: InteractionTrace | None) -> None:
        if scope_key(trace.principal, trace.session_id) != self.view.scope:
            raise ConversationOperationConflict("轮次作用域错误")
        if previous is None:
            self.frame.starts.append(trace)
        else:
            if previous.turn_id != trace.turn_id or trace.revision != previous.revision + 1:
                raise ConversationOperationConflict("轮次修订不连续")
            self.frame.changes[trace.turn_id] = difference(trace, previous)
        self.live[trace.turn_id] = trace

    def set_interaction(self, turn_id: TurnId, kind: InteractionKind | None) -> None:
        self.frame.interactions[turn_id] = kind

    def set_model_work(self, turn_id: TurnId, ready_at: float | None) -> None:
        self.frame.retries[turn_id] = ready_at

    def finish(self, scope: ExecutionScope) -> None:
        self.finished.add(scope)

    def goal(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> GoalFacts:
        return GoalFacts(self._read(scope_key(principal, session_id)))

    def insert_goal_round(self, trace: InteractionTrace) -> GoalChange:
        return GoalChange(
            version=len(self.view.goals), rounds_started=trace.goal_round.round_number, operation="round_started"
        )

    def deferred_state(self, turn_id: TurnId) -> DeferredTurnState | None:
        if self._frame and turn_id in self.frame.deferred:
            return self.frame.deferred[turn_id].state
        view = self._owner(turn_id)
        return view.state(turn_id) if view else None

    def is_result_turn_open(self, turn_id: TurnId) -> bool:
        trace = self.latest(turn_id)
        return trace is not None and trace.job_result is not None and trace.final_message is None

    def save_deferred(self, turn_id: TurnId, state: DeferredTurnState, ready_at: float | None) -> None:
        self.frame.deferred[turn_id] = DeferredEntry(state=state, ready_at=ready_at)

    def due(self, now: float, scope: Scope | None) -> Iterator[tuple[TurnId, DeferredTurnState]]:
        views = (self._read(scope),) if scope else self._all()
        entries = (
            (e.ready_at, key, e.state)
            for v in views
            for key, e in v.deferred.items()
            if e.ready_at is not None and e.ready_at <= now
        )
        for _, key, state in sorted(entries):
            yield key, state

    def reservations(self, output_path: str) -> Iterator[tuple[TurnId, DeferredTurnState]]:
        for view in self._all():
            for key, entry in view.deferred.items():
                if any(output_path in item.output_paths for item in entry.state.reservations):
                    yield key, entry.state

    def model(self, scope: Scope) -> SavedSessionModel:
        return self._read(scope).model

    def save_model(self, scope: Scope, choice: SavedSessionModel) -> None:
        if choice.selection is None or scope != self.view.scope:
            raise ValueError("仅可保存当前会话的显式模型选择")
        self.frame.model = choice

    def queued_plan(self, scope: Scope) -> PlanModeSelection | None:
        plans = self._read(scope).plans
        if self._frame and self.frame.scope == scope and self.frame.plans:
            plans = plans | {e.command.client_request_id: e for e in self.frame.plans}
        return next((e.selection for e in plans.values() if e.selection.state == "queued"), None)

    def replay_plan(self, scope: Scope, command: PlanModeCommand) -> PlanModeSelection | None:
        entry = self._read(scope).plans.get(command.client_request_id)
        if entry and entry.command != command:
            raise ConversationOperationConflict("此规划请求标识已用于其他操作")
        return entry.selection if entry else None

    def record_plan(self, scope: Scope, command: PlanModeCommand, selection: PlanModeSelection) -> None:
        self.frame.plans.append(PlanEntry(command=command, selection=selection))

    def settle_plan(self, scope: Scope, selection: PlanModeSelection) -> None:
        entry = self._read(scope).plans.get(selection.client_request_id)
        if entry is None or entry.selection.state != "queued":
            raise ConversationOperationConflict("待领取的规划选择已变化")
        self.record_plan(scope, entry.command, selection)

    def ready_plans(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]:
        return tuple(
            (v.principal, v.scope[2])
            for v in self._all()
            if (q := self.queued_plan(v.scope)) and q.target_turn_id is not None
        )

    def waiting_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]:
        return tuple(
            (v.principal, v.scope[2])
            for v in self._all()
            if any(
                e.change.state == "queued"
                or (
                    e.change.mode == "followup"
                    and e.change.state == "bound"
                    and v.latest(e.change.bound_turn_id).final_message is None
                )
                for e in v.inputs.values()
            )
        )

    def bound(self, turn_id: TurnId) -> bool:
        view = self._owner(turn_id)
        return view is not None and any(
            e.change.bound_turn_id == turn_id and e.change.mode == "followup" for e in view.inputs.values()
        )

    def steers(self, turn_id: TurnId) -> tuple[TurnSteeringRequest, ...]:
        view = self._owner(turn_id)
        return inbox.steers(view, turn_id) if view else ()

    def team_pending(self, turn_id: TurnId) -> bool:
        view = self._owner(turn_id)
        return bool(view and context_inbox.queued(view, turn_id, targeted=False, general=False))

    def prior_target(self, message: TeamMessage) -> TurnId | None:
        for view in self._all():
            row = view.contexts.get((TEAM_PRODUCER, message.event_id))
            if row:
                if view.scope != self.view.scope:
                    raise ConversationOperationConflict("团队消息标识已绑定其他收件人")
                return row.fact.target_turn_id
        return None

    def submit_context(self, scope: Scope, fact: InjectedContext, *, closed: bool) -> ContextDelivery:
        if scope != self.view.scope:
            raise ConversationOperationConflict("消息收件会话不一致")
        return context_inbox.submit(self.view, self.frame, fact, closed=closed)

    def pending_context(self, trace: InteractionTrace, *, targeted: bool, general: bool) -> tuple[InjectedContext, ...]:
        view = self._read(scope_key(trace.principal, trace.session_id))
        return context_inbox.queued(view, trace.turn_id, targeted=targeted, general=general)[:16]

    def bind_context(self, trace: InteractionTrace, step: int, facts: tuple[InjectedContext, ...]) -> None:
        context_inbox.bind(self.view, self.frame, trace, step, facts)
