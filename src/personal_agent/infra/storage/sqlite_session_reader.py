"""Read committed session history without claiming a writer or initializing a database."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from threading import local

from personal_agent.application.conversation.deferred_results import DeferredTurnState
from personal_agent.application.conversation.errors import (
    ConversationOperationConflict,
    ConversationOperationNotFound,
)
from personal_agent.application.conversation.models import (
    ConversationMessage,
    ConversationSessionSummary,
    DelegatedTurnSource,
    InteractionTrace,
)
from personal_agent.application.conversation.session_inbox import (
    SessionInput,
    SessionInputReceipt,
    input_blocker,
    submitted_turn_id,
)
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    SessionId,
    TurnId,
)
from personal_agent.plugins.core.session_data.commits import scope_key
from personal_agent.plugins.core.session_data.deferred_journal import (
    DeferredTurnTransaction,
)
from personal_agent.plugins.core.session_data.journal import (
    SESSION_TITLE_LENGTH,
    SessionSnapshot,
    validate_turn_ref,
)

from . import sqlite_session_inbox
from .conversation_revision import decode_revision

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

TAIL = """SELECT id, number FROM turn WHERE tenant_id=? AND user_id=? AND session_id=?
ORDER BY number DESC LIMIT 1"""


@dataclass(slots=True)
class _DecodedSession:
    principal: AuthenticatedPrincipal
    session_id: SessionId
    traces: dict[str, InteractionTrace] = field(default_factory=dict)


class SessionDecodeCache(local):
    """Keep only verified revisions while this thread owns the session writer."""

    def __init__(self) -> None:
        self.current: _DecodedSession | None = None

    @contextmanager
    def scope(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> Iterator[None]:
        previous = self.current
        self.current = _DecodedSession(principal, session_id)
        try:
            yield
        finally:
            self.current = previous

    def remember(self, trace: InteractionTrace) -> None:
        session = self.current
        if session is not None and trace.principal == session.principal and trace.session_id == session.session_id:
            session.traces[trace.turn_id] = trace


class SqliteSessionReader:
    """A short snapshot per operation. Transactional consumers supply their own connection."""

    def __init__(self, root: Path, *, cache: SessionDecodeCache | None = None) -> None:
        self._uri = (root.resolve() / "sessions.sqlite3").as_uri() + "?mode=ro"
        self._cache = cache if cache is not None else SessionDecodeCache()

    def connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._uri, uri=True)

    @contextmanager
    def snapshot(self) -> Iterator[sqlite3.Connection]:
        with closing(self.connect()) as db, db:
            db.execute("BEGIN")
            yield db

    def open(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SessionSnapshot:
        with self.snapshot() as db:
            tail = self.tail_row(db, principal, session_id)
            row = sqlite_session_inbox.head(db, principal, session_id)
            return SessionSnapshot(
                tail=self.latest(db, tail[0]) if tail is not None else None,
                head=sqlite_session_inbox.pending(
                    row, principal, session_id, submitted_turn_id(principal, session_id, row[1]),
                ) if row is not None else None,
            )

    def child_activations(self, parent: ParentTaskBinding, *, active_only: bool = False) -> tuple[DelegatedTurnSource, ...]:
        with self.snapshot() as db:
            trace = self.latest(db, parent.turn_id)
            origin_id = trace.job_result.origin.turn_id if trace is not None and trace.job_result else parent.turn_id
            origin = self.latest(db, origin_id) if origin_id != parent.turn_id else None
            state = self.deferred_state(db, origin_id) or DeferredTurnState()
            return DeferredTurnTransaction(trace, state, origin=origin).child_activations(parent, active_only=active_only)

    def _trace(
        self, db: sqlite3.Connection, run_ref: str, revision: int, messages: tuple[ConversationMessage, ...],
    ) -> InteractionTrace:
        session = self._cache.current
        cached = session.traces.get(run_ref) if session is not None else None
        if cached is not None and cached.revision == revision and cached.messages == messages:
            return cached
        with closing(db.execute(
            "SELECT number, facts FROM revision WHERE turn_id = ? AND number <= ? ORDER BY number DESC",
            (run_ref, revision),
        )) as revisions:
            trace = decode_revision(revisions, revision=revision, messages=messages)
        self._cache.remember(trace)
        return trace

    def decode_timeline(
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

    def latest(self, db: sqlite3.Connection, run_ref: str) -> InteractionTrace | None:
        session = self._cache.current
        cached = session.traces.get(run_ref) if session is not None else None
        if cached is not None:
            (latest_revision,) = db.execute("SELECT MAX(number) FROM revision WHERE turn_id = ?", (run_ref,)).fetchone()
            if latest_revision == cached.revision:
                return cached
        rows = db.execute(_TIMELINE, (run_ref, None, run_ref)).fetchall()
        return self.decode_timeline(db, rows, all_turns=False)[0] if rows else None

    def get(self, turn_id: str) -> InteractionTrace | None:
        validate_turn_ref(turn_id)
        with self.snapshot() as db:
            return self.latest(db, turn_id)

    @staticmethod
    def deferred_state(db: sqlite3.Connection, turn_id: TurnId) -> DeferredTurnState | None:
        row = db.execute("SELECT state FROM turn_deferred WHERE turn_id=?", (turn_id,)).fetchone()
        return DeferredTurnState.model_validate_json(row[0]) if row is not None else None

    @staticmethod
    def tail_row(db: sqlite3.Connection, principal: AuthenticatedPrincipal,
                 session_id: SessionId) -> tuple[TurnId, int] | None:
        return db.execute(TAIL, scope_key(principal, session_id)).fetchone()

    def get_revision(self, turn_id: TurnId, revision: int) -> InteractionTrace | None:
        """Open a consistent snapshot for an independent diagnostics read."""
        validate_turn_ref(turn_id)
        with self.snapshot() as db:
            return self.at_revision(db, turn_id, revision)

    def at_revision(self, db: sqlite3.Connection, turn_id: TurnId, revision: int) -> InteractionTrace | None:
        if not db.execute("SELECT 1 FROM revision WHERE turn_id=? AND number=?", (turn_id, revision)).fetchone():
            return None
        rows = db.execute(_TIMELINE, (turn_id, revision, turn_id)).fetchall()
        return self.decode_timeline(db, rows, all_turns=False)[0] if rows else None

    def session_runs(self, *, principal: AuthenticatedPrincipal, session_id: SessionId) -> tuple[InteractionTrace, ...]:
        with self.snapshot() as db:
            rows = db.execute(
                """SELECT turn.id, revision.number, turn.input_role, turn.input_text, turn.predecessor_reply
                FROM turn JOIN revision ON revision.turn_id = turn.id
                AND revision.number = (SELECT MAX(r.number) FROM revision r WHERE r.turn_id = turn.id)
                WHERE turn.tenant_id=? AND turn.user_id=? AND turn.session_id=? ORDER BY turn.number""",
                (principal.tenant_id, principal.user_id, session_id),
            ).fetchall()
            return self.decode_timeline(db, rows, all_turns=True)

    def list_sessions(self, *, principal: AuthenticatedPrincipal) -> tuple[ConversationSessionSummary, ...]:
        with self.snapshot() as db:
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
            ).fetchall()
            reservations = db.execute("""SELECT i.session_id,i.text,NULL FROM session_input i
                WHERE i.tenant_id=? AND i.user_id=? AND i.creates_session=1 AND i.state='queued'
                  AND NOT EXISTS (SELECT 1 FROM turn t WHERE (t.tenant_id,t.user_id,t.session_id)
                                  = (i.tenant_id,i.user_id,i.session_id))
                ORDER BY i.sequence DESC""", (principal.tenant_id, principal.user_id)).fetchall()
            return tuple(
                ConversationSessionSummary(
                    session_id=session_id, title=text[:SESSION_TITLE_LENGTH],
                    latest_turn_id=turn_id,
                )
                for session_id, text, turn_id in (*reservations, *rows)
            )

    def last_turn(self, *, principal: AuthenticatedPrincipal, session_id: SessionId) -> InteractionTrace | None:
        with self.snapshot() as db:
            tail = self.tail_row(db, principal, session_id)
            return self.latest(db, tail[0]) if tail is not None else None

    def read_frozen_history(self, trace: InteractionTrace) -> tuple[InteractionTrace, ...]:
        """Read the requested revision and its frozen predecessors."""
        with self.snapshot() as db:
            run_ref = trace.turn_id
            rows = db.execute(_TIMELINE, (run_ref, trace.revision, run_ref)).fetchall()
            return self.decode_timeline(db, rows, all_turns=True)

    @staticmethod
    def check_session(db: sqlite3.Connection, scope: tuple[str, str, SessionId]) -> None:
        tenant_id, user_id, session_id = scope
        principal = AuthenticatedPrincipal(tenant_id=tenant_id, user_id=user_id)
        if (db.execute(TAIL, scope).fetchone() is not None
                or sqlite_session_inbox.reserved(db, principal, session_id)):
            return
        if (db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='session_goal_change'").fetchone()
                and db.execute(
                    "SELECT 1 FROM session_goal_change WHERE tenant_id=? AND user_id=? AND session_id=? LIMIT 1", scope,
                ).fetchone()):
            return
        raise ConversationOperationNotFound("会话不存在")

    def require_session(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None:
        with self.snapshot() as db:
            self.check_session(db, scope_key(principal, session_id))

    def input_receipt(self, db, principal, session_id, row, tail_row) -> SessionInputReceipt:
        trace = self.latest(db, row[5]) if row[5] is not None else None
        blocker, reason = None, None
        if row[3] == "queued" and row[2] == "followup":
            first = sqlite_session_inbox.head(db, principal, session_id)
            if first[0] != row[0]:
                reason = "earlier_input"
            if tail_row is not None:
                tail = self.latest(db, tail_row[0])
                state = self.deferred_state(db, tail.turn_id)
                reason = input_blocker(tail, state) or reason
                blocker = tail if reason != "earlier_input" and reason is not None else None
        return sqlite_session_inbox.receipt(row, session_id, trace=trace, blocker=blocker, reason=reason)

    def session_inputs(self, principal: AuthenticatedPrincipal, session_id: SessionId, *, after: int = 0,
                       limit: int = 100, goal_session_exists: bool = False) -> tuple[SessionInputReceipt, ...]:
        with self.snapshot() as db:
            tail = self.tail_row(db, principal, session_id)
            rows = sqlite_session_inbox.rows(db, principal, session_id, after, limit)
            if not rows and tail is None and not goal_session_exists:
                if not sqlite_session_inbox.rows(db, principal, session_id, 0, 1):
                    raise ConversationOperationNotFound("会话不存在")
            return tuple(self.input_receipt(db, principal, session_id, row, tail) for row in rows)

    def session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str,
                      *, replay: SessionInput | None = None) -> SessionInputReceipt | None:
        with self.snapshot() as db:
            row = sqlite_session_inbox.read(db, principal, session_id, request_id)
            if row is None:
                return None
            if replay is not None:
                sqlite_session_inbox.check_replay(row, replay)
            tail = self.tail_row(db, principal, session_id)
            return self.input_receipt(db, principal, session_id, row, tail)
