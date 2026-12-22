"""Commit index and consistent read projection for the Web observation feed."""

import logging
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from threading import Lock
from uuid import uuid4

from personal_agent.application.conversation.deferred_results import DeferredTurnState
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
from personal_agent.application.conversation.session_events import TurnSubscriptions
from personal_agent.application.conversation.session_goal import SessionGoalView
from personal_agent.application.conversation.session_inbox import (
    SessionInputReceipt,
    input_blocker,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
    SessionId,
)
from personal_agent.plugins.core.session_data.commits import (
    Change,
    CommitBatch,
    CommitCodec,
    GoalChange,
    InputChange,
    Scope,
    SessionCommit,
    TurnChange,
    scope_key,
)
from personal_agent.plugins.session.session_projection.cache import ProjectionHead
from personal_agent.plugins.session.session_projection.replay import CommitWindow, ProjectionLog

from . import (
    sqlite_task_outcome,
    sqlite_turn_messages,
)
from . import sqlite_session_inbox as inbox
from .conversation_cursors import SignedObservationCursors
from .sqlite_session_reader import SqliteSessionReader

_LOGGER = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS session_change_identity (
    id INTEGER PRIMARY KEY CHECK (id=1), secret BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS session_change (
    tenant_id TEXT NOT NULL, user_id TEXT NOT NULL, session_id TEXT NOT NULL,
    seq INTEGER NOT NULL, items TEXT NOT NULL,
    PRIMARY KEY(tenant_id,user_id,session_id,seq)
) WITHOUT ROWID;
"""
_SCOPE = "tenant_id=? AND user_id=? AND session_id=?"
PAGE = 64


def head(db: sqlite3.Connection, scope: Scope) -> int:
    return db.execute(f"SELECT COALESCE(MAX(seq),0) FROM session_change WHERE {_SCOPE}", scope).fetchone()[0]


def _write_commit(db: sqlite3.Connection, codec: CommitCodec, scope: Scope, items: tuple[Change, ...]) -> None:
    seq = head(db, scope) + 1
    db.execute("INSERT INTO session_change VALUES (?,?,?,?,?)",
               (*scope, seq, codec.encode(items)))
    sqlite_turn_messages.index_commit(db, scope, seq, items)
    sqlite_task_outcome.index_commit(db, scope, seq, items)


class SessionTransaction(CommitBatch):
    def __init__(self, db: sqlite3.Connection, *, write: bool) -> None:
        super().__init__(write=write)
        self.db = db
        self.finished: set[ExecutionScope] = set()


def input_change(row) -> InputChange:
    seq, key, mode, state, target, bound, step, reason, *_ = row
    return InputChange(sequence=seq, client_request_id=key, mode=mode, state=state, target_turn_id=target,
                       bound_turn_id=bound, after_step=step, reason=reason)


def goal_change(db: sqlite3.Connection, scope: Scope, operation: str) -> GoalChange:
    version, goal_id = db.execute(f"""SELECT sequence,json_extract(result,'$.goal.id')
        FROM session_goal_change WHERE {_SCOPE} ORDER BY sequence DESC LIMIT 1""", scope).fetchone()
    rounds = db.execute("SELECT COALESCE(MAX(number),0) FROM session_goal_round WHERE goal_id=?",
                        (goal_id,)).fetchone()[0]
    return GoalChange(version=version, rounds_started=rounds, operation=operation)


def _goal(db: sqlite3.Connection, scope: Scope, ref: GoalChange | None) -> SessionGoalView:
    if ref is None:
        return SessionGoalView()
    result, = db.execute(f"SELECT result FROM session_goal_change WHERE {_SCOPE} AND sequence=?",
                         (*scope, ref.version)).fetchone()
    goal = SessionGoalView.model_validate_json(result).goal
    return SessionGoalView(goal=goal.model_copy(update={"rounds_started": ref.rounds_started}) if goal else None)


def _lifecycle_revision(ref: TurnChange, trace: InteractionTrace) -> LifecycleRevision:
    return LifecycleRevision(ref.number, TurnActivityFacts(trace, ref.waiting, ref.deferred_closed))


class SqliteSessionObservation:
    def __init__(self, connect: Callable[[], sqlite3.Connection], reader: SqliteSessionReader,
                 subscriptions: TurnSubscriptions, codec: CommitCodec) -> None:
        self._codec = codec
        self._connect = connect
        self._reader = reader
        self._subscriptions = subscriptions
        self._lock = Lock()
        self._listeners: dict[Scope, set[Callable[[], None]]] = {}
        with closing(self._connect()) as db, db:
            db.executescript(SCHEMA + sqlite_turn_messages.SCHEMA + sqlite_task_outcome.SCHEMA)
            db.execute("INSERT OR IGNORE INTO session_change_identity VALUES (1,?)", (uuid4().bytes + uuid4().bytes,))
            secret, = db.execute("SELECT secret FROM session_change_identity WHERE id=1").fetchone()
            self.cursors = SignedObservationCursors(secret)
            self._identity = canonical_digest((secret.hex(), codec.record_identity))

    @contextmanager
    def transaction(self, *, write: bool) -> Iterator[SessionTransaction]:
        connect = self._connect if write else self._reader.connect
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            tx = SessionTransaction(db, write=write)
            try:
                yield tx
            finally:
                batch = tx.seal()
            if batch is not None:
                _write_commit(db, self._codec, *batch)
        for scope in tx.finished:
            self._subscriptions.release(scope)
        if batch is not None:
            self.notify(batch[0])

    @contextmanager
    def subscribe(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                  hint: Callable[[], None]) -> Iterator[None]:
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
        with self._reader.snapshot() as db:
            return tuple((session_id, seq) for session_id, seq in db.execute("""
                SELECT session_id, MAX(seq) FROM session_change
                WHERE tenant_id=? AND user_id=? GROUP BY session_id
                """, (principal.tenant_id, principal.user_id)) if not session_id.startswith("child_"))

    def idle(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> IdleSessionFact | None:
        """Pin root, admitted child deliveries and runnable continuations to one commit."""
        scope = scope_key(principal, session_id)
        with self.transaction(write=False) as tx:
            db = tx.db
            sequence = head(db, scope)
            if not sequence or session_id.startswith("child_"):
                raise ConversationOperationNotFound("会话不存在")
            queued = inbox.head(db, principal, session_id)
            tail = self._reader.tail_row(db, principal, session_id)
            if tail is None:
                return None if queued else IdleSessionFact(sequence, None)
            if db.execute("SELECT 1 FROM turn_model_work WHERE turn_id=? AND ready_at=0", (tail[0],)).fetchone():
                return None
            trace = self._reader.latest(db, tail[0])
            state = self._reader.deferred_state(db, tail[0])
            activity = TurnActivityFacts.from_committed(trace, state)
            if activity.state in {"pending", "waiting_results"}:
                return None
            parked = activity.state == "waiting_user"
            if not parked and queued and input_blocker(trace, state) is None:
                return None
            for member_scope, deferred, ready_at in self._managed_work(db, scope):
                if deferred.awaiting_child_delivery():
                    return None
                if member_scope == scope and not parked and ready_at == 0:
                    return None
            fact = self._turn_fact(db, trace, tail[1], activity.waiting, activity.deferred_closed, sequence)
            return IdleSessionFact(sequence, fact)

    @staticmethod
    def _managed_work(db: sqlite3.Connection, root: Scope) -> Iterator[tuple[Scope, DeferredTurnState, float | None]]:
        scopes = [root]
        visited = {root}
        while scopes:
            scope = scopes.pop()
            for raw, ready_at in db.execute(f"""SELECT state,ready_at FROM turn_deferred
                    JOIN turn ON turn.id=turn_deferred.turn_id WHERE {_SCOPE}""", scope):
                state = DeferredTurnState.model_validate_json(raw)
                yield scope, state, ready_at
                for reservation in state.reservations:
                    if reservation.child_ref is not None:
                        child = (scope[0], scope[1], reservation.child_ref)
                        if child not in visited:
                            visited.add(child)
                            scopes.append(child)

    def history(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                select: SelectTurns) -> tuple[TurnObservationFact, ...]:
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")
        scope = scope_key(principal, session_id)
        with self._reader.snapshot() as db:
            log = self._log(db, scope, head(db, scope))
            turns = self._history(db, scope, log.head.through, select(log))
        if not turns:
            raise ConversationOperationNotFound("会话不存在")
        return turns

    def _history(self, db: sqlite3.Connection, scope: Scope, through: int,
                 turns: tuple[TurnChange, ...]) -> tuple[TurnObservationFact, ...]:
        # Preserve non-Web predecessors when rebuilding the original conversation messages.
        rows = db.execute("""
            SELECT t.id,t.number,t.input_role,t.input_text,t.predecessor_reply,
                   (SELECT MAX(r.number) FROM revision r WHERE r.turn_id=t.id)
            FROM turn AS t WHERE t.tenant_id=? AND t.user_id=? AND t.session_id=? ORDER BY t.number
            """, scope)
        refs = {ref.turn_id: ref for ref in turns}
        timeline = []
        for turn_id, number, role, text, prior_reply, latest in rows:
            ref = refs.get(turn_id)
            if ref is not None and ref.number != number:
                raise ConversationOperationConflict("会话轮次头与轮次序号不一致")
            timeline.append((turn_id, ref.revision if ref else latest, role, text, prior_reply))
        facts = []
        for trace in self._reader.decode_timeline(db, timeline, all_turns=True):
            if trace.source_platform != "web":
                continue
            ref = refs.pop(trace.turn_id, None)
            if ref is None or scope_key(trace.principal, trace.session_id) != scope:
                raise ConversationOperationConflict("可见轮次缺少对应会话的提交位置")
            facts.append(self._turn_fact(db, trace, ref.number, ref.waiting, ref.deferred_closed, through))
        if refs:
            raise ConversationOperationConflict("会话投影指向不存在的可见轮次")
        return tuple(facts)

    def _commits(self, db: sqlite3.Connection, scope: Scope, after: int, through: int) -> tuple[SessionCommit, ...]:
        rows = db.execute(f"""SELECT seq,items FROM session_change WHERE {_SCOPE} AND seq>? AND seq<=?
            ORDER BY seq LIMIT ?""", (*scope, after, through, PAGE)).fetchall()
        return self._codec.page(after, rows)

    def _revision(self, db: sqlite3.Connection, scope: Scope, ref: TurnChange) -> InteractionTrace:
        trace = self._reader.at_revision(db, ref.turn_id, ref.revision)
        if (trace is None or trace.source_platform != "web"
                or scope_key(trace.principal, trace.session_id) != scope):
            raise ConversationOperationConflict("会话变更缺少对应的可见轮次修订")
        return trace

    def projection_head(self, principal: AuthenticatedPrincipal, session_id: SessionId, *, cold: bool) -> ProjectionHead:
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")
        scope = scope_key(principal, session_id)
        with self._reader.snapshot() as db:
            return self._head(db, scope, head(db, scope), cold=cold)

    def _head(self, db: sqlite3.Connection, scope: Scope, maximum: int, *, cold: bool) -> ProjectionHead:
        if not maximum:
            raise ConversationOperationNotFound("会话不存在")
        if cold:
            count, = db.execute(f"SELECT COUNT(*) FROM session_change WHERE {_SCOPE}", scope).fetchone()
            if count != maximum:
                raise ConversationOperationConflict("会话投影提交序号不连续")
        first = db.execute(f"SELECT items FROM session_change WHERE {_SCOPE} AND seq=1", scope).fetchone()
        if first is None:
            raise ConversationOperationConflict("会话投影缺少初始提交")
        return ProjectionHead(canonical_digest((self._identity, scope, first[0])), maximum)

    def _log(self, db: sqlite3.Connection, scope: Scope, maximum: int) -> ProjectionLog:
        return ProjectionLog(self._head(db, scope, maximum, cold=True),
                             lambda after, through: self._commits(db, scope, after, through))

    def projection_page(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, after: int, through: int,
    ) -> tuple[SessionCommit, ...]:
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")
        with self._reader.snapshot() as db:
            return self._commits(db, scope_key(principal, session_id), after, through)

    def read_lifecycle(self, principal: AuthenticatedPrincipal, session_id: SessionId, after: int,
                       select: SelectLifecycle) -> LifecyclePage:
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")
        scope = scope_key(principal, session_id)
        with self._reader.snapshot() as db:
            maximum = head(db, scope)
            commits = self._commits(db, scope, after, maximum)
            if not commits:
                if maximum == after:
                    return LifecyclePage(after, ())
                raise ConversationOperationConflict("会话生命周期提交序号不连续")
            return LifecyclePage(commits[-1].seq, tuple(
                _lifecycle_revision(ref, self._revision(db, scope, ref)) for ref in select(after, commits)))

    def read(self, principal: AuthenticatedPrincipal, session_id: SessionId, after: int | None,
             select: SelectObservation) -> SessionObservationRead:
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")
        scope = scope_key(principal, session_id)
        with self._reader.snapshot() as db:
            maximum = head(db, scope)
            if not maximum:
                raise ConversationOperationNotFound("会话不存在")
            if after == maximum:
                return SessionObservationRead(maximum, (), (), (), None)
            if after is not None and after < maximum:
                commits = self._commits(db, scope, after, maximum)
                if commits:
                    return self._changes(db, principal, session_id, maximum, commits, select(CommitWindow(after, commits)))
            state = select(self._log(db, scope, maximum))
            turns = self._history(db, scope, maximum, state.turns)
            tail = (turns[-1].trace.turn_id,) if turns else None
            rows = inbox.rows(db, principal, session_id, 0, -1)
            if tuple(input_change(row) for row in rows) != state.inputs:
                raise ConversationOperationConflict("会话输入投影与提交回执不一致")
            receipts = tuple(self._reader.input_receipt(db, principal, session_id, row, tail) for row in rows)
            return SessionObservationRead(maximum, (), turns, receipts, _goal(db, scope, state.goal),
                reset=after is not None, plan_selection=state.plan_selection, sandbox_mode=state.sandbox_mode)

    def _changes(self, db: sqlite3.Connection, principal: AuthenticatedPrincipal, session_id: SessionId,
                 maximum: int, commits: tuple[SessionCommit, ...], delta: ObservationRefs) -> SessionObservationRead:
        through = commits[-1].seq
        scope = scope_key(principal, session_id)
        facts = []
        for ref in delta.turns:
            trace = self._revision(db, scope, ref)
            facts.append(self._turn_fact(db, trace, ref.number, ref.waiting, ref.deferred_closed, through))
        receipts = {}
        tail = self._reader.tail_row(db, principal, session_id) if through == maximum else None
        for ref in delta.inputs:
            key = ref.client_request_id
            row = inbox.read(db, principal, session_id, key)
            if row is not None and row[3] == ref.state:
                receipts[key] = self._reader.input_receipt(db, principal, session_id, row, tail)
            else:
                receipts[key] = SessionInputReceipt(session_id=session_id, **ref.model_dump(exclude={"kind"}))
        if through == maximum and (delta.turns or delta.inputs):
            for row in inbox.queued_rows(db, principal, session_id):
                receipts[row[1]] = self._reader.input_receipt(db, principal, session_id, row, tail)
        return SessionObservationRead(through, commits, tuple(facts), tuple(receipts.values()),
            _goal(db, scope, delta.goal) if delta.goal is not None else None, goal_changed=delta.goal is not None,
            plan_selection=delta.plan_selection, plan_selection_changed=delta.plan_selection is not None,
            sandbox_mode=delta.sandbox_mode)

    @staticmethod
    def _turn_fact(db: sqlite3.Connection, trace: InteractionTrace, number: int, waiting: bool,
                   deferred_closed: bool, through: int) -> TurnObservationFact:
        messages = sqlite_turn_messages.committed_messages(db, trace, through=through, waiting=waiting,
                                                           deferred_closed=deferred_closed)
        return TurnObservationFact(trace, number, waiting, deferred_closed, messages)
