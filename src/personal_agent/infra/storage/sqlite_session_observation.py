"""Commit index and consistent read projection for the Web observation feed."""

import logging
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from threading import Lock
from uuid import uuid4

from personal_agent.application.conversation.deferred_results import DeferredTurnState
from personal_agent.application.conversation.errors import ConversationOperationConflict, ConversationOperationNotFound
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.observation.activity import TurnActivityFacts
from personal_agent.application.conversation.observation.lifecycle_reader import LifecyclePage, LifecycleRevision, SelectLifecycle
from personal_agent.plugins.session.session_projection.cache import ProjectionHead
from personal_agent.plugins.core.session_data.commits import (
    Change, CommitCodec, GoalChange, InputChange, SessionCommit, TurnChange,
)
from personal_agent.application.conversation.observation.session_observation import (
    IdleSessionFact, ObservationDelta, SelectChanges, SessionObservationRead, TurnObservationFact,
)
from personal_agent.application.conversation.observation.turn_updates import turn_updates as plan_turn_updates
from personal_agent.application.conversation.session_events import TurnSubscriptions
from personal_agent.application.conversation.session_goal import SessionGoalView
from personal_agent.application.conversation.session_inbox import SessionInputReceipt, input_blocker
from personal_agent.plugins.core.session_data.records import PluginRecord
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, SessionId

from . import sqlite_plan_mode, sqlite_session_sandbox, sqlite_task_outcome, sqlite_turn_messages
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
CREATE TABLE IF NOT EXISTS session_turn_observation_head (
    turn_id TEXT PRIMARY KEY REFERENCES turn(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    ordinal INTEGER NOT NULL
) WITHOUT ROWID;
"""
Scope = tuple[str, str, str]
_SCOPE = "tenant_id=? AND user_id=? AND session_id=?"
PAGE = 64


def head(db: sqlite3.Connection, scope: Scope) -> int:
    return db.execute(f"SELECT COALESCE(MAX(seq),0) FROM session_change WHERE {_SCOPE}", scope).fetchone()[0]


def _write_commit(db: sqlite3.Connection, codec: CommitCodec, scope: Scope, items: tuple[Change, ...]) -> None:
    seq = head(db, scope) + 1
    db.execute("INSERT INTO session_change VALUES (?,?,?,?,?)",
               (*scope, seq, codec.encode(items)))
    db.executemany("""INSERT INTO session_turn_observation_head VALUES (?,?,?)
        ON CONFLICT(turn_id) DO UPDATE SET seq=excluded.seq, ordinal=excluded.ordinal""",
        ((item.turn_id, seq, ordinal) for ordinal, item in enumerate(items) if isinstance(item, TurnChange)))
    sqlite_turn_messages.index_commit(db, scope, seq, items)
    sqlite_task_outcome.index_commit(db, scope, seq, items)


class SessionAppend:
    """Append-only access to the current transaction's ordered session changes."""

    def __init__(self, scope: Scope) -> None:
        self._scope = scope
        self._items: list[Change] | None = []

    def append(self, change: Change) -> None:
        if self._items is None:
            raise RuntimeError("会话追加事务已结束")
        self._items.append(change)

    def _seal(self) -> tuple[Scope, tuple[Change, ...]] | None:
        items, self._items = self._items, None
        return (self._scope, tuple(items)) if items else None


class SessionTransaction:
    def __init__(self, db: sqlite3.Connection, *, write: bool) -> None:
        self.db = db
        self._write = write
        self.finished: set[ExecutionScope] = set()
        self._closed = False
        self._session: SessionAppend | None = None

    def session(self, scope: Scope) -> SessionAppend:
        if self._closed or not self._write:
            raise RuntimeError("会话追加需要有效的写事务")
        if self._session is None:
            self._session = SessionAppend(scope)
        elif self._session._scope != scope:
            raise ConversationOperationConflict("一个写事务只能向同一会话追加变更")
        return self._session

    def _seal(self) -> tuple[Scope, tuple[Change, ...]] | None:
        self._closed = True
        return self._session._seal() if self._session is not None else None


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


def _goal(db: sqlite3.Connection, scope: Scope, ref: GoalChange | None = None) -> SessionGoalView:
    if ref is None:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='session_goal_change'").fetchone()
        if not exists or not db.execute(f"SELECT 1 FROM session_goal_change WHERE {_SCOPE} LIMIT 1", scope).fetchone():
            return SessionGoalView()
        ref = goal_change(db, scope, "snapshot")
    result, = db.execute(f"SELECT result FROM session_goal_change WHERE {_SCOPE} AND sequence=?",
                         (*scope, ref.version)).fetchone()
    goal = SessionGoalView.model_validate_json(result).goal
    return SessionGoalView(goal=goal.model_copy(update={"rounds_started": ref.rounds_started}) if goal else None)


def turn_updates(db: sqlite3.Connection, trace: InteractionTrace, previous: InteractionTrace | None, *,
                 state: DeferredTurnState | None, prior_state: DeferredTurnState | None) -> tuple[Change, ...]:
    scope = inbox.scope_key(trace.principal, trace.session_id)

    def number() -> int:
        value, = db.execute("SELECT number FROM turn WHERE id=?", (trace.turn_id,)).fetchone()
        return value

    return plan_turn_updates(trace, previous, state=state, prior_state=prior_state, load_number=number,
        load_published_slots=lambda: tuple(item.reference
            for item in sqlite_turn_messages.references(db, scope, trace.turn_id)))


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
                batch = tx._seal()
            if batch is not None:
                _write_commit(db, self._codec, *batch)
        for scope in tx.finished:
            self._subscriptions.release(scope)
        if batch is not None:
            self.notify(batch[0])

    @contextmanager
    def subscribe(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                  hint: Callable[[], None]) -> Iterator[None]:
        scope = inbox.scope_key(principal, session_id)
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
        scope = inbox.scope_key(principal, session_id)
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

    def history(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> tuple[TurnObservationFact, ...]:
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")
        with self._reader.snapshot() as db:
            maximum = head(db, inbox.scope_key(principal, session_id))
            turns = self._history(db, principal, session_id, maximum)
        if not turns:
            raise ConversationOperationNotFound("会话不存在")
        return turns

    def _history(self, db: sqlite3.Connection, principal: AuthenticatedPrincipal,
                 session_id: SessionId, through: int) -> tuple[TurnObservationFact, ...]:
        return tuple(self._turn_fact(db, trace, ref.number, ref.waiting, ref.deferred_closed, through)
                     for ref, trace in self._timeline(db, principal, session_id, through))

    def _timeline(self, db: sqlite3.Connection, principal: AuthenticatedPrincipal,
                  session_id: SessionId, through: int) -> Iterator[tuple[TurnChange, InteractionTrace]]:
        rows = db.execute("""
            SELECT t.id,t.number,t.input_role,t.input_text,t.predecessor_reply,
                   json_extract(c.items, '$[' || h.ordinal || ']'),
                   CASE WHEN h.turn_id IS NULL THEN (SELECT MAX(r.number) FROM revision r WHERE r.turn_id=t.id) END
            FROM turn AS t
            LEFT JOIN session_turn_observation_head AS h ON h.turn_id=t.id
            LEFT JOIN session_change AS c ON c.tenant_id=t.tenant_id AND c.user_id=t.user_id
                 AND c.session_id=t.session_id AND c.seq=h.seq AND h.seq<=?
            WHERE t.tenant_id=? AND t.user_id=? AND t.session_id=?
            ORDER BY t.number
            """, (through, *inbox.scope_key(principal, session_id))).fetchall()
        timeline = []
        refs = {}
        for turn_id, number, role, text, prior_reply, raw, unobserved_revision in rows:
            if raw is None:
                timeline.append((turn_id, unobserved_revision, role, text, prior_reply))
                continue
            ref = TurnChange.model_validate_json(raw)
            if (ref.turn_id, ref.number) != (turn_id, number):
                raise ConversationOperationConflict("会话轮次头与提交引用不一致")
            refs[turn_id] = ref
            timeline.append((turn_id, ref.revision, role, text, prior_reply))
        traces = self._reader.decode_timeline(db, timeline, all_turns=True)
        for trace in traces:
            if trace.source_platform != "web":
                continue
            ref = refs.get(trace.turn_id)
            if ref is None:
                raise ConversationOperationConflict("可见轮次缺少会话提交位置")
            yield ref, trace

    def _commits(self, db: sqlite3.Connection, scope: Scope, after: int, through: int) -> tuple[SessionCommit, ...]:
        rows = db.execute(f"""SELECT seq,items FROM session_change WHERE {_SCOPE} AND seq>? AND seq<=?
            ORDER BY seq LIMIT ?""", (*scope, after, through, PAGE)).fetchall()
        if any(seq != after + i for i, (seq, _) in enumerate(rows, 1)):
            return ()
        return tuple(self._codec.decode(seq, items) for seq, items in rows)

    def _revision(self, db: sqlite3.Connection, scope: Scope, ref: TurnChange) -> InteractionTrace:
        trace = self._reader.at_revision(db, ref.turn_id, ref.revision)
        if (trace is None or trace.source_platform != "web"
                or inbox.scope_key(trace.principal, trace.session_id) != scope):
            raise ConversationOperationConflict("会话变更缺少对应的可见轮次修订")
        return trace

    def projection_head(self, principal: AuthenticatedPrincipal, session_id: SessionId, *, cold: bool) -> ProjectionHead:
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")
        scope = inbox.scope_key(principal, session_id)
        with self._reader.snapshot() as db:
            maximum = head(db, scope)
            if not maximum:
                raise ConversationOperationNotFound("会话不存在")
            if cold:
                # A cached prefix must not conceal a missing commit. Scan the scope index, not its payloads.
                count, = db.execute(f"SELECT COUNT(*) FROM session_change WHERE {_SCOPE}", scope).fetchone()
                if count != maximum:
                    raise ConversationOperationConflict("会话投影提交序号不连续")
            first = db.execute(f"SELECT items FROM session_change WHERE {_SCOPE} AND seq=1", scope).fetchone()
            if first is None:
                raise ConversationOperationConflict("会话投影缺少初始提交")
            return ProjectionHead(canonical_digest((self._identity, scope, first[0])), maximum)

    def projection_page(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, after: int, through: int,
    ) -> tuple[SessionCommit, ...]:
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")
        with self._reader.snapshot() as db:
            return self._commits(db, inbox.scope_key(principal, session_id), after, through)

    def read_lifecycle(self, principal: AuthenticatedPrincipal, session_id: SessionId, after: int,
                       select: SelectLifecycle) -> LifecyclePage:
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")
        scope = inbox.scope_key(principal, session_id)
        with self._reader.snapshot() as db:
            maximum = head(db, scope)
            commits = self._commits(db, scope, after, maximum)
            if not commits:
                if maximum == after:
                    return LifecyclePage(after, ())
                return LifecyclePage(maximum, tuple(_lifecycle_revision(ref, trace)
                    for ref, trace in self._timeline(db, principal, session_id, maximum)))
            return LifecyclePage(commits[-1].seq, tuple(
                _lifecycle_revision(ref, self._revision(db, scope, ref)) for ref in select(after, commits)))

    def read(self, principal: AuthenticatedPrincipal, session_id: SessionId, after: int | None,
             select: SelectChanges) -> SessionObservationRead:
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")
        scope = inbox.scope_key(principal, session_id)
        with self._reader.snapshot() as db:
            maximum = head(db, scope)
            if not maximum:
                raise ConversationOperationNotFound("会话不存在")
            if after == maximum:
                return SessionObservationRead(maximum, (), (), (), None)
            if after is not None and after < maximum:
                commits = self._commits(db, scope, after, maximum)
                if commits:
                    return self._changes(db, principal, session_id, maximum, commits, select(after, commits))
            turns = self._history(db, principal, session_id, maximum)
            tail = (turns[-1].trace.turn_id,) if turns else None
            receipts = tuple(self._reader.input_receipt(db, principal, session_id, row, tail)
                             for row in inbox.rows(db, principal, session_id, 0, -1))
            return SessionObservationRead(maximum, (), turns, receipts, _goal(db, scope), reset=after is not None,
                plan_selection=sqlite_plan_mode.latest_selection(db, scope), sandbox_mode=sqlite_session_sandbox.read_selection(db, scope))

    def _changes(self, db: sqlite3.Connection, principal: AuthenticatedPrincipal, session_id: SessionId,
                 maximum: int, commits: tuple[SessionCommit, ...], delta: ObservationDelta) -> SessionObservationRead:
        through = commits[-1].seq
        scope = inbox.scope_key(principal, session_id)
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


class SqliteRecordSink:
    """Append only to an existing session, atomically with the observed-head check."""

    def __init__(self, observation: SqliteSessionObservation, reader: SqliteSessionReader) -> None:
        self._observation = observation
        self._reader = reader

    def append_record(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, record: PluginRecord, *, expected_seq: int,
    ) -> int:
        scope = inbox.scope_key(principal, session_id)
        with self._observation.transaction(write=True) as tx:
            self._reader.check_session(tx.db, scope)
            if head(tx.db, scope) != expected_seq:
                raise ConversationOperationConflict("会话提交位置已改变")
            tx.session(scope).append(record)
        return expected_seq + 1
