"""Persist ordered conversation turns and their committed revisions in SQLite."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from personal_agent.application.conversation.deferred_journal import DeferredTurnTransaction
from personal_agent.application.conversation.deferred_results import DeferredTurnState
from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.journal import (
    SESSION_TITLE_LENGTH, InMemoryInteractionJournal, session_lock_key, validate_turn_ref,
)
from personal_agent.application.conversation.journal_lock import exclusive_run_lock
from personal_agent.application.conversation.models import (
    ConversationMessage, ConversationSessionSummary, InteractionTrace, SessionId, TurnSteeringRequest,
)
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, TurnId

from .conversation_revision import decode_revision, encode_revision
from .sqlite_session_goal import SqliteSessionGoalStore, admit_goal_round

_SCHEMA = """
CREATE TABLE IF NOT EXISTS turn (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    number INTEGER NOT NULL,
    input_role TEXT NOT NULL CHECK (input_role IN ('user', 'system')),
    input_text TEXT NOT NULL,
    predecessor_id TEXT,
    predecessor_revision INTEGER,
    predecessor_reply TEXT,
    UNIQUE (tenant_id, user_id, session_id, number),
    FOREIGN KEY (predecessor_id, predecessor_revision) REFERENCES revision(turn_id, number)
);
CREATE TABLE IF NOT EXISTS revision (
    turn_id TEXT NOT NULL REFERENCES turn(id),
    number INTEGER NOT NULL,
    facts TEXT NOT NULL,
    PRIMARY KEY (turn_id, number)
);
CREATE TABLE IF NOT EXISTS turn_steering_inbox (
    sequence INTEGER PRIMARY KEY,
    turn_id TEXT NOT NULL REFERENCES turn(id),
    request_id TEXT NOT NULL,
    user_text TEXT NOT NULL,
    UNIQUE(turn_id, request_id)
);
CREATE TABLE IF NOT EXISTS turn_deferred (
    turn_id TEXT PRIMARY KEY REFERENCES turn(id),
    state TEXT NOT NULL,
    ready_at REAL
);
CREATE INDEX IF NOT EXISTS turn_deferred_ready ON turn_deferred(ready_at) WHERE ready_at IS NOT NULL;
"""

_TIMELINE = """
WITH RECURSIVE lineage(id, revision) AS (
    SELECT ?, COALESCE(?, (SELECT MAX(number) FROM revision WHERE turn_id = ?))
    UNION ALL
    SELECT turn.predecessor_id, turn.predecessor_revision
    FROM lineage JOIN turn ON turn.id = lineage.id
    WHERE turn.predecessor_id IS NOT NULL
)
SELECT turn.id, revision.number, turn.input_role, turn.input_text, turn.predecessor_reply
FROM lineage
JOIN turn ON turn.id = lineage.id
LEFT JOIN revision ON revision.turn_id = lineage.id AND revision.number = lineage.revision
ORDER BY turn.number
"""

_TAIL = """SELECT id, number FROM turn WHERE tenant_id=? AND user_id=? AND session_id=?
ORDER BY number DESC LIMIT 1"""


@dataclass(slots=True)
class _DecodedSession:
    principal: AuthenticatedPrincipal
    session_id: SessionId
    traces: dict[str, InteractionTrace] = field(default_factory=dict)


class SqliteInteractionJournal(InMemoryInteractionJournal):
    """Persist ordered revisions and consume steering atomically."""

    def __init__(self, root: Path) -> None:
        super().__init__()
        self._root = root.resolve()
        self._root.mkdir(parents=True, exist_ok=True)
        self._database = self._root / "sessions.sqlite3"
        self._decoded_session: ContextVar[_DecodedSession | None] = ContextVar(
            "decoded_session", default=None,
        )
        with closing(self._connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(_SCHEMA)

    @contextmanager
    def exclusive_session(self, *, principal: AuthenticatedPrincipal, session_id: SessionId) -> Iterator[None]:
        key = session_lock_key(principal, session_id)
        root = self._root.resolve()
        with exclusive_run_lock(f"file:{os.path.normcase(str(root))}:conversation:{key}",
                                root.parent / "conversation_locks" / f"{key}.lock"):
            token = self._decoded_session.set(_DecodedSession(principal, session_id))
            try:
                yield
            finally:
                self._decoded_session.reset(token)

    def exclusive_run(self, run_ref: str):
        validate_turn_ref(run_ref)
        root = self._root.resolve()
        return exclusive_run_lock(
            f"file:{os.path.normcase(str(root))}:{run_ref}",
            root / run_ref / ".writer.lock",
        )

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._database)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        return db

    def session_goal_store(self) -> SqliteSessionGoalStore:
        return SqliteSessionGoalStore(self._connect)

    def _remember(self, trace: InteractionTrace) -> None:
        session = self._decoded_session.get()
        if session is not None and trace.principal == session.principal and trace.session_id == session.session_id:
            session.traces[trace.turn_id] = trace

    def _trace(
        self, db: sqlite3.Connection, run_ref: str, revision: int, messages: tuple[ConversationMessage, ...],
    ) -> InteractionTrace:
        session = self._decoded_session.get()
        cached = session.traces.get(run_ref) if session is not None else None
        if cached is not None and cached.revision == revision and cached.messages == messages:
            return cached
        with closing(db.execute(
            "SELECT number, facts FROM revision WHERE turn_id = ? AND number <= ? ORDER BY number DESC",
            (run_ref, revision),
        )) as revisions:
            trace = decode_revision(revisions, revision=revision, messages=messages)
        self._remember(trace)
        return trace

    def _decode_timeline(
        self, db: sqlite3.Connection, rows: list[tuple[str, int | None, str, str, str | None]], *, all_turns: bool,
    ) -> tuple[InteractionTrace, ...]:
        messages: list[ConversationMessage] = []
        traces: list[InteractionTrace] = []
        tail = len(rows) - 1
        for index, (run_ref, revision, input_role, input_text, previous_reply) in enumerate(rows):
            if previous_reply is not None:
                messages.append(ConversationMessage(role="assistant", content=previous_reply))
            messages.append(ConversationMessage(role=input_role, content=input_text))
            if not all_turns and index != tail:
                continue
            if revision is None:
                raise ConversationOperationConflict("会话前驱修订未提交")
            traces.append(self._trace(db, run_ref, revision, tuple(messages)))
        return tuple(traces)

    def _latest(self, db: sqlite3.Connection, run_ref: str) -> InteractionTrace | None:
        session = self._decoded_session.get()
        cached = session.traces.get(run_ref) if session is not None else None
        if cached is not None:
            (latest_revision,) = db.execute("SELECT MAX(number) FROM revision WHERE turn_id = ?", (run_ref,)).fetchone()
            if latest_revision == cached.revision:
                return cached
        rows = db.execute(_TIMELINE, (run_ref, None, run_ref)).fetchall()
        return self._decode_timeline(db, rows, all_turns=False)[0] if rows else None

    def get(self, turn_id: str) -> InteractionTrace | None:
        validate_turn_ref(turn_id)
        with closing(self._connect()) as db:
            return self._latest(db, turn_id)

    def put(self, trace: InteractionTrace, *, expected_revision: int | None = None) -> None:
        with self.exclusive_run(trace.turn_id), self._deferred_turn(trace.turn_id, write=True) as turn:
            turn.trace = trace
            turn.expected_revision = expected_revision

    @staticmethod
    def _deferred_state(db: sqlite3.Connection, turn_id: TurnId) -> DeferredTurnState | None:
        row = db.execute("SELECT state FROM turn_deferred WHERE turn_id=?", (turn_id,)).fetchone()
        return DeferredTurnState.model_validate_json(row[0]) if row is not None else None

    @contextmanager
    def _deferred_turn(self, turn_id: TurnId, *, write: bool = False) -> Iterator[DeferredTurnTransaction]:
        validate_turn_ref(turn_id)
        with closing(self._connect()) as db:
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                previous = self._latest(db, turn_id)
                saved = self._deferred_state(db, turn_id)
                state = saved if saved is not None else DeferredTurnState()
                turn = DeferredTurnTransaction(previous, state,
                                               workspace_writer=lambda path: self._find_workspace_writer(db, path))
                yield turn
                if not write:
                    return
                trace = turn.trace
                revision_changed = trace is not None and trace != previous
                if trace is not None and revision_changed:
                    self._write_revision(db, turn, trace, previous)
                if turn.state != state or (saved is not None and revision_changed):
                    ready_at = turn.ready_at(datetime.now(UTC))
                    if turn.state != state:
                        db.execute("""INSERT INTO turn_deferred(turn_id, state, ready_at) VALUES (?, ?, ?)
                                      ON CONFLICT(turn_id) DO UPDATE SET state=excluded.state, ready_at=excluded.ready_at""",
                                   (turn_id, turn.state.model_dump_json(), ready_at))
                    else:
                        db.execute("UPDATE turn_deferred SET ready_at=? WHERE turn_id=? AND ready_at IS NOT ?",
                                   (ready_at, turn_id, ready_at))
            if trace is not None and revision_changed:
                self._remember(trace)

    def _write_revision(
        self, db: sqlite3.Connection, turn: DeferredTurnTransaction,
        trace: InteractionTrace, previous: InteractionTrace | None,
    ) -> None:
        self._check_revision(trace, previous, turn.expected_revision)
        queued = self._read_steering(db, trace.turn_id) if (
            trace.final_message is not None or trace.steering != (previous.steering if previous else ())
        ) else ()
        claimed = self.check_steering_commit(trace, previous, queued)
        turn.close_after_workspace_rejection()
        turn.check_final(previous)
        turn.check_delivery_inputs(previous)
        if previous is None:
            self._insert_turn(db, trace)
        db.execute("INSERT INTO revision VALUES (?, ?, ?)", (
            trace.turn_id, trace.revision, encode_revision(trace, previous),
        ))
        if claimed:
            db.executemany("DELETE FROM turn_steering_inbox WHERE turn_id=? AND request_id=?", (
                (trace.turn_id, item.client_request_id) for item in queued[:claimed]
            ))

    def ready_deferred_turns(self) -> tuple[ParentTaskBinding, ...]:
        now = datetime.now(UTC)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            rows = db.execute("SELECT state FROM turn_deferred WHERE ready_at<=? ORDER BY ready_at, turn_id",
                              (now.timestamp(),)).fetchall()
            return tuple(parent for (state,) in rows
                         for parent in DeferredTurnState.model_validate_json(state).ready_parents(now))

    def _find_workspace_writer(self, db: sqlite3.Connection, output_path: str) -> str | None:
        rows = db.execute("""SELECT DISTINCT deferred.turn_id, deferred.state
                             FROM turn_deferred AS deferred, json_each(deferred.state, '$.reservations') AS reservation,
                                  json_each(reservation.value, '$.output_paths') AS output
                             WHERE output.value=?""", (output_path,))
        for turn_id, state in rows:
            trace = self._latest(db, turn_id)
            if trace is None:
                raise ConversationOperationConflict("产物写入者缺少所属轮次")
            writer = DeferredTurnState.model_validate_json(state).active_writer_for(
                output_path, turn_finished=trace.final_message is not None,
            )
            if writer is not None:
                return writer
        return None

    @staticmethod
    def _read_steering(db: sqlite3.Connection, run_ref: str) -> tuple[TurnSteeringRequest, ...]:
        return tuple(TurnSteeringRequest(client_request_id=request_id, text=text)
                     for request_id, text in db.execute(
                         "SELECT request_id, user_text FROM turn_steering_inbox WHERE turn_id=? ORDER BY sequence",
                         (run_ref,),
                     ))

    def pending_steering(self, run_ref: str) -> tuple[TurnSteeringRequest, ...]:
        with closing(self._connect()) as db:
            return self._read_steering(db, run_ref)

    def submit_steering(self, scope: ExecutionScope, request: TurnSteeringRequest, *, active: bool) -> None:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            trace = self._latest(db, scope.turn_id)
            queued = self._read_steering(db, scope.turn_id)
            state = self._deferred_state(db, scope.turn_id)
            waiting = state.waiting if state is not None else None
            if self.validate_steering_submission(trace, scope, request, queued, active=active,
                                                 deferred_waiting=waiting is not None):
                db.execute("INSERT INTO turn_steering_inbox(turn_id, request_id, user_text) VALUES (?, ?, ?)",
                           (scope.turn_id, request.client_request_id, request.text))
                if waiting is not None:
                    updated = state.model_copy(update={"waiting": waiting.model_copy(update={"wake_requested": True})})
                    db.execute("UPDATE turn_deferred SET state=?, ready_at=0 WHERE turn_id=?",
                               (updated.model_dump_json(), scope.turn_id))

    def _insert_turn(self, db: sqlite3.Connection, trace: InteractionTrace) -> None:
        scope = (trace.principal.tenant_id, trace.principal.user_id, trace.session_id)
        tail = db.execute(_TAIL, scope).fetchone()
        input_role = "system" if trace.goal_round is not None else "user"
        if (not trace.messages or trace.messages[-1].role != input_role
                or (trace.goal_round is not None and trace.source_platform != "web")):
            raise ConversationOperationConflict("轮次输入与登记的来源不符")
        predecessor = self._latest(db, tail[0]) if tail is not None else None
        if predecessor is None:
            if len(trace.messages) != 1:
                raise ConversationOperationConflict("新会话只能提交本次用户输入")
            number, parent_id, parent_revision, parent_reply = 1, None, None, None
        else:
            if (len(trace.messages) != len(predecessor.messages) + 2
                    or trace.messages[-2].role != "assistant"
                    or trace.messages[:-2] != predecessor.messages):
                raise ConversationOperationConflict("已提交的会话前驱变化，请重新提交")
            number = tail[1] + 1
            parent_id, parent_revision = predecessor.turn_id, predecessor.revision
            parent_reply = trace.messages[-2].content
        db.execute("INSERT INTO turn VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            trace.turn_id, *scope, number, input_role, trace.messages[-1].content,
            parent_id, parent_revision, parent_reply,
        ))
        if trace.goal_round is not None:
            admit_goal_round(db, trace.principal, trace.session_id, trace.goal_round, trace.turn_id)

    def session_runs(self, *, principal: AuthenticatedPrincipal, session_id: SessionId) -> tuple[InteractionTrace, ...]:
        with closing(self._connect()) as db:
            rows = db.execute(
                """SELECT turn.id, revision.number, turn.input_role, turn.input_text, turn.predecessor_reply
                FROM turn JOIN revision ON revision.turn_id = turn.id
                AND revision.number = (SELECT MAX(r.number) FROM revision r WHERE r.turn_id = turn.id)
                WHERE turn.tenant_id=? AND turn.user_id=? AND turn.session_id=? ORDER BY turn.number""",
                (principal.tenant_id, principal.user_id, session_id),
            ).fetchall()
            return self._decode_timeline(db, rows, all_turns=True)

    def list_sessions(self, *, principal: AuthenticatedPrincipal) -> tuple[ConversationSessionSummary, ...]:
        with closing(self._connect()) as db:
            rows = db.execute(
                """WITH tails AS (
                    SELECT tenant_id, user_id, session_id, MAX(number) AS number
                    FROM turn WHERE tenant_id=? AND user_id=?
                    GROUP BY tenant_id, user_id, session_id
                )
                SELECT tails.session_id,
                    CASE WHEN first.input_role='user' THEN first.input_text
                         ELSE json_extract(initial.facts, '$.goal_round.objective') END,
                    latest.id
                FROM tails
                JOIN turn AS first USING (tenant_id, user_id, session_id)
                JOIN turn AS latest USING (tenant_id, user_id, session_id)
                JOIN revision AS initial ON initial.turn_id=first.id AND initial.number=1
                WHERE first.number=1 AND latest.number=tails.number
                ORDER BY latest.rowid DESC""",
                (principal.tenant_id, principal.user_id),
            )
            return tuple(
                ConversationSessionSummary(
                    session_id=session_id, title=text[:SESSION_TITLE_LENGTH],
                    latest_turn_id=turn_id,
                )
                for session_id, text, turn_id in rows
            )

    def last_turn(self, *, principal: AuthenticatedPrincipal, session_id: SessionId) -> InteractionTrace | None:
        with closing(self._connect()) as db:
            tail = db.execute(_TAIL, (principal.tenant_id, principal.user_id, session_id)).fetchone()
            return self._latest(db, tail[0]) if tail is not None else None

    def read_frozen_history(self, trace: InteractionTrace) -> tuple[InteractionTrace, ...]:
        """Read the requested revision and its frozen predecessors."""
        with closing(self._connect()) as db:
            run_ref = trace.turn_id
            rows = db.execute(_TIMELINE, (run_ref, trace.revision, run_ref)).fetchall()
            return self._decode_timeline(db, rows, all_turns=True)
