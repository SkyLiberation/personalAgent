"""Consistent read projection and post-commit notifications for the Web observation feed."""

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from threading import Lock

from personal_agent.application.conversation.errors import (
    ConversationOperationConflict,
    ConversationOperationNotFound,
)
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.observation.activity import (
    TurnActivityFacts,
)
from personal_agent.application.conversation.observation.lifecycle_reader import (
    LifecyclePage,
    LifecycleRevision,
    SelectLifecycle,
)
from personal_agent.application.conversation.observation.session_observation import (
    IdleSessionFact,
    ObservationRefs,
    SelectObservation,
    SelectTurns,
    SessionObservationRead,
    TurnObservationFact,
)
from personal_agent.application.conversation.session_goal import SessionGoalView
from personal_agent.application.conversation.session_inbox import (
    SessionInputReceipt,
    input_blocker,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    SessionId,
)
from personal_agent.plugins.core.session_data.commits import (
    CommitCodec,
    GoalChange,
    Scope,
    SessionCommit,
    TurnChange,
    scope_key,
)
from personal_agent.plugins.session.session_projection.cache import ProjectionHead
from personal_agent.plugins.session.session_projection.replay import (
    CommitWindow,
    ProjectionLog,
)

from . import inbox, turn_messages
from .cursors import SignedObservationCursors
from .events import SessionView
from .reader import SessionReader

_LOGGER = logging.getLogger(__name__)

PAGE = 64


def _goal(view: SessionView, ref: GoalChange | None) -> SessionGoalView:
    if ref is None:
        return SessionGoalView()
    goal = view.goals[ref.version - 1].view.goal
    return SessionGoalView(goal=goal.model_copy(update={"rounds_started": ref.rounds_started}) if goal else None)


def _lifecycle_revision(ref: TurnChange, trace: InteractionTrace) -> LifecycleRevision:
    return LifecycleRevision(ref.number, TurnActivityFacts(trace, ref.waiting, ref.deferred_closed))


class SessionObservation:
    def __init__(self, reader: SessionReader, codec: CommitCodec, secret: bytes) -> None:
        self._codec = codec
        self._reader = reader
        self._lock = Lock()
        self._listeners: dict[Scope, set[Callable[[], None]]] = {}
        self.cursors = SignedObservationCursors(secret)
        self._identity = canonical_digest((secret.hex(), codec.record_identity))

    @contextmanager
    def subscribe(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, hint: Callable[[], None]
    ) -> Iterator[None]:
        scope = scope_key(principal, session_id)
        with self._lock:
            self._listeners.setdefault(scope, set()).add(hint)
        try:
            yield
        finally:
            with self._lock:
                listeners = self._listeners[scope]
                listeners.remove(hint)
                if not listeners:
                    del self._listeners[scope]

    def notify(self, scope: Scope) -> None:
        """Signal committed changes only. Subscribers always recheck their own durable facts."""
        with self._lock:
            listeners = tuple(self._listeners.get(scope, ()))
        for hint in listeners:
            try:
                hint()
            except Exception:
                # Notifications carry no state. A failed hint falls back to the next water-level check.
                _LOGGER.exception("会话观测订阅者处理已提交变更失败")

    def lifecycle_heads(self, principal: AuthenticatedPrincipal) -> tuple[tuple[SessionId, int], ...]:
        return tuple(
            (v.scope[2], len(v.commits))
            for v in self._reader.logs.scan()
            if v.principal == principal and v.commits and not v.scope[2].startswith("child_")
        )

    def _view(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SessionView:
        view = self._reader.logs.view(scope_key(principal, session_id))
        if session_id.startswith("child_") or not view.commits:
            raise ConversationOperationNotFound("会话不存在")
        return view

    def idle(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> IdleSessionFact | None:
        view = self._view(principal, session_id)
        sequence = len(view.commits)
        queued, trace = inbox.head(view), view.tail
        if trace is None:
            return None if queued else IdleSessionFact(sequence, None)
        if view.retries.get(trace.turn_id) == 0:
            return None
        state = view.state(trace.turn_id)
        activity = TurnActivityFacts.from_committed(trace, state)
        if activity.state in {"pending", "waiting_results"}:
            return None
        parked = activity.state == "waiting_user"
        if not parked and queued and input_blocker(trace, state) is None:
            return None
        pending = [view]
        seen = {view.scope}
        while pending:
            current = pending.pop()
            for work in current.deferred.values():
                if work.state.awaiting_child_delivery() or (current is view and not parked and work.ready_at == 0):
                    return None
                for reservation in work.state.reservations:
                    if reservation.child_ref:
                        child = scope_key(principal, reservation.child_ref)
                        if child not in seen:
                            pending.append(self._reader.logs.view(child))
                            seen.add(child)
        fact = self._turn_fact(view, trace, len(view.turns), activity.waiting, activity.deferred_closed, sequence)
        return IdleSessionFact(sequence, fact)

    def history(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, select: SelectTurns
    ) -> tuple[TurnObservationFact, ...]:
        view = self._view(principal, session_id)
        return self._history(view, select(self._log(view)))

    def _history(self, view: SessionView, turns: tuple[TurnChange, ...]) -> tuple[TurnObservationFact, ...]:
        refs = {ref.turn_id: ref for ref in turns}
        facts = []
        for number, (turn_id, turn) in enumerate(view.turns.items(), 1):
            if turn.initial.source_platform != "web":
                continue
            ref = refs.pop(turn_id, None)
            if ref is None or ref.number != number:
                raise ConversationOperationConflict("会话轮次与提交位置不一致")
            facts.append(
                self._turn_fact(
                    view, self._revision(view, ref), number, ref.waiting, ref.deferred_closed, len(view.commits)
                )
            )
        if refs:
            raise ConversationOperationConflict("会话投影指向不存在的可见轮次")
        return tuple(facts)

    def _commits(self, view: SessionView, after: int, through: int) -> tuple[SessionCommit, ...]:
        return tuple(
            self._codec.decode(seq, batch)
            for seq, batch in enumerate(view.commits[after : min(through, after + PAGE)], after + 1)
        )

    @staticmethod
    def _revision(view: SessionView, ref: TurnChange) -> InteractionTrace:
        trace = view.revision(ref.turn_id, ref.revision)
        if (
            trace is None
            or trace.source_platform != "web"
            or scope_key(trace.principal, trace.session_id) != view.scope
        ):
            raise ConversationOperationConflict("会话变更缺少对应的可见轮次修订")
        return trace

    def projection_head(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, *, cold: bool
    ) -> ProjectionHead:
        return self._head(self._view(principal, session_id))

    def _head(self, view: SessionView) -> ProjectionHead:
        return ProjectionHead(
            canonical_digest((self._identity, view.scope, view.commits[0].model_dump_json())), len(view.commits)
        )

    def _log(self, view: SessionView) -> ProjectionLog:
        return ProjectionLog(self._head(view), lambda after, through: self._commits(view, after, through))

    def projection_page(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, after: int, through: int
    ) -> tuple[SessionCommit, ...]:
        return self._commits(self._view(principal, session_id), after, through)

    def read_lifecycle(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, after: int, select: SelectLifecycle
    ) -> LifecyclePage:
        view = self._view(principal, session_id)
        commits = self._commits(view, after, len(view.commits))
        if not commits:
            if len(view.commits) == after:
                return LifecyclePage(after, ())
            raise ConversationOperationConflict("会话生命周期提交序号不连续")
        return LifecyclePage(
            commits[-1].seq,
            tuple(_lifecycle_revision(ref, self._revision(view, ref)) for ref in select(after, commits)),
        )

    def read(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, after: int | None, select: SelectObservation
    ) -> SessionObservationRead:
        view = self._view(principal, session_id)
        maximum = len(view.commits)
        if after == maximum:
            return SessionObservationRead(maximum, (), (), (), None)
        if after is not None and 0 <= after < maximum:
            commits = self._commits(view, after, maximum)
            return self._changes(view, commits, select(CommitWindow(after, commits)))
        state = select(self._log(view))
        turns = self._history(view, state.turns)
        if tuple(entry.change for entry in view.inputs.values()) != state.inputs:
            raise ConversationOperationConflict("会话输入投影与提交回执不一致")
        receipts = tuple(inbox.receipt(view, entry) for entry in view.inputs.values())
        return SessionObservationRead(
            maximum,
            (),
            turns,
            receipts,
            _goal(view, state.goal),
            reset=after is not None,
            plan_selection=state.plan_selection,
            sandbox_mode=state.sandbox_mode,
        )

    def _changes(
        self, view: SessionView, commits: tuple[SessionCommit, ...], delta: ObservationRefs
    ) -> SessionObservationRead:
        through = commits[-1].seq
        facts = tuple(
            self._turn_fact(view, self._revision(view, ref), ref.number, ref.waiting, ref.deferred_closed, through)
            for ref in delta.turns
        )
        receipts = {}
        current = through == len(view.commits)
        for ref in delta.inputs:
            key = ref.client_request_id
            entry = view.inputs.get(key)
            if entry and entry.change.state == ref.state:
                receipts[key] = inbox.receipt(view, entry, check_tail=current)
            else:
                receipts[key] = SessionInputReceipt(session_id=view.scope[2], **ref.model_dump(exclude={"kind"}))
        if current and (delta.turns or delta.inputs):
            for key, entry in view.inputs.items():
                if entry.change.state == "queued":
                    receipts[key] = inbox.receipt(view, entry)
        return SessionObservationRead(
            through,
            commits,
            facts,
            tuple(receipts.values()),
            _goal(view, delta.goal) if delta.goal is not None else None,
            goal_changed=delta.goal is not None,
            plan_selection=delta.plan_selection,
            plan_selection_changed=delta.plan_selection is not None,
            sandbox_mode=delta.sandbox_mode,
        )

    @staticmethod
    def _turn_fact(
        view: SessionView, trace: InteractionTrace, number: int, waiting: bool, deferred_closed: bool, through: int
    ) -> TurnObservationFact:
        messages = turn_messages.committed_messages(
            view, trace, through=through, waiting=waiting, deferred_closed=deferred_closed
        )
        return TurnObservationFact(trace, number, waiting, deferred_closed, messages)
