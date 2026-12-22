"""Persist ordered conversation turns and their committed revisions in SQLite."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from personal_agent.application.conversation.models import (
    SessionId,
)
from personal_agent.application.conversation.session_events import TurnSubscriptions
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.plugins.core.session_data.commits import CommitCodec
from personal_agent.plugins.core.session_data.journal import (
    session_lock_key,
    validate_turn_ref,
)
from personal_agent.plugins.core.session_data.journal_lock import exclusive_run_lock

from . import (
    sqlite_context_inbox,
    sqlite_plan_mode,
    sqlite_session_inbox,
    sqlite_session_model,
    sqlite_session_sandbox,
)
from . import sqlite_session_observation as observation
from .sqlite_session_facts import SqliteSessionFacts
from .sqlite_session_goal import SqliteSessionGoalStore
from .sqlite_session_reader import SessionDecodeCache, SqliteSessionReader
from .sqlite_session_sandbox import SqliteSessionSandboxStore
from .sqlite_task_outcome import SqliteTaskOutcomeReader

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
CREATE TABLE IF NOT EXISTS turn_deferred (
    turn_id TEXT PRIMARY KEY REFERENCES turn(id),
    state TEXT NOT NULL,
    ready_at REAL
);
CREATE INDEX IF NOT EXISTS turn_deferred_ready ON turn_deferred(ready_at) WHERE ready_at IS NOT NULL;
CREATE TABLE IF NOT EXISTS turn_model_work (
    turn_id TEXT PRIMARY KEY REFERENCES turn(id),
    ready_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS turn_model_work_ready ON turn_model_work(ready_at);
CREATE TABLE IF NOT EXISTS turn_waiting_interaction (
    turn_id TEXT PRIMARY KEY REFERENCES turn(id),
    kind TEXT NOT NULL CHECK (kind IN ('question','plan-review','approval','workspace-approval'))
);
"""


class SqliteSessionPersistence:
    """Own database connections, writer leases and the transaction-local facts adapter."""

    def __init__(self, root: Path, codec: CommitCodec) -> None:
        self.subscriptions = TurnSubscriptions()
        self._root = root.resolve()
        self._root.mkdir(parents=True, exist_ok=True)
        self._database = self._root / "sessions.sqlite3"
        self._cache = SessionDecodeCache()
        self.readonly = SqliteSessionReader(self._root, cache=self._cache)
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(_SCHEMA + sqlite_session_inbox.SESSION_INBOX_SCHEMA + sqlite_context_inbox.SCHEMA
                             + sqlite_session_model.SCHEMA + sqlite_plan_mode.SCHEMA + sqlite_session_sandbox.SCHEMA)
        self.observation = observation.SqliteSessionObservation(self.connect, self.readonly, self.subscriptions, codec)
        self.task_outcomes = SqliteTaskOutcomeReader(self.readonly.connect, self.readonly.at_revision, self.readonly.deferred_state)

    def session_sandbox_store(self) -> SqliteSessionSandboxStore:
        return SqliteSessionSandboxStore(self.connect, self.observation, require_session=self.readonly.check_session)

    def ready_model_retry_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]:
        with self.readonly.snapshot() as db:
            rows = db.execute("""SELECT DISTINCT tenant_id, user_id, session_id
                FROM turn_model_work JOIN turn ON turn.id=turn_model_work.turn_id
                WHERE ready_at<=? ORDER BY ready_at""", (datetime.now(UTC).timestamp(),)).fetchall()
        return tuple((AuthenticatedPrincipal(tenant_id=tenant, user_id=user), session) for tenant, user, session in rows)

    def waiting_interaction_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId, Literal["question", "plan-review", "approval", "workspace-approval"]], ...]:
        with self.readonly.snapshot() as db:
            rows = db.execute("""SELECT tenant_id, user_id, session_id, kind FROM turn_waiting_interaction
                JOIN turn ON turn.id=turn_waiting_interaction.turn_id""").fetchall()
        return tuple((AuthenticatedPrincipal(tenant_id=tenant, user_id=user), session, kind)
                     for tenant, user, session, kind in rows)

    @contextmanager
    def open_writer(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> Iterator[None]:
        key = session_lock_key(principal, session_id)
        root = self._root.resolve()
        with exclusive_run_lock(f"file:{os.path.normcase(str(root))}:conversation:{key}",
                                root.parent / "conversation_locks" / f"{key}.lock"):
            with self._cache.scope(principal, session_id):
                yield

    def exclusive_run(self, run_ref: str):
        validate_turn_ref(run_ref)
        root = self._root.resolve()
        return exclusive_run_lock(
            f"file:{os.path.normcase(str(root))}:{run_ref}",
            root / run_ref / ".writer.lock",
        )

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._database)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        return db

    def session_goal_store(self) -> SqliteSessionGoalStore:
        return SqliteSessionGoalStore(self.connect, self.observation)

    @contextmanager
    def transaction(self, *, write: bool) -> Iterator[SqliteSessionFacts]:
        with self.observation.transaction(write=write) as tx:
            facts = SqliteSessionFacts(tx, self.readonly)
            yield facts
        for trace in facts.revisions:
            self._cache.remember(trace)
