"""Persist the explicit sandbox mode in the session observation transaction."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from typing import TYPE_CHECKING

from personal_agent.application.conversation.observation.session_observation import SessionSandboxModeChanged
from personal_agent.application.workspace.sandbox import SandboxSelection
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId

from .sqlite_session_inbox import scope_key

if TYPE_CHECKING:
    from .sqlite_session_observation import Scope, SqliteSessionObservation


SCHEMA = """
CREATE TABLE IF NOT EXISTS session_sandbox_mode (
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    PRIMARY KEY (tenant_id, user_id, session_id)
) WITHOUT ROWID;
"""


def read_selection(db: sqlite3.Connection, scope: Scope) -> SandboxSelection | None:
    row = db.execute("""
        SELECT mode, revision FROM session_sandbox_mode
        WHERE tenant_id=? AND user_id=? AND session_id=?
        """, scope).fetchone()
    if row is None:
        return None
    return SandboxSelection(mode=row[0], revision=row[1])


class SqliteSessionSandboxStore:
    def __init__(self, connect: Callable[[], sqlite3.Connection], observation: SqliteSessionObservation, *,
                 require_session: Callable[[sqlite3.Connection, Scope], None]) -> None:
        self._connect = connect
        self._observation = observation
        self._require_session = require_session

    def get(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SandboxSelection | None:
        with closing(self._connect()) as db:
            return read_selection(db, scope_key(principal, session_id))

    def save(self, principal: AuthenticatedPrincipal, session_id: SessionId, selection: SandboxSelection, *,
             expected_revision: int) -> bool:
        if selection.revision != expected_revision + 1 or expected_revision < 0:
            raise ValueError("会话沙箱模式修订号必须逐次递增。")
        scope = scope_key(principal, session_id)
        with self._observation.transaction(write=True) as tx:
            self._require_session(tx.db, scope)
            current = read_selection(tx.db, scope)
            if expected_revision != (current.revision if current is not None else 0):
                return False
            tx.db.execute("""
                INSERT INTO session_sandbox_mode (tenant_id, user_id, session_id, mode, revision) VALUES (?,?,?,?,?)
                ON CONFLICT(tenant_id, user_id, session_id) DO UPDATE SET mode=excluded.mode, revision=excluded.revision
                """, (*scope, selection.mode, selection.revision))
            tx.session(scope).append(SessionSandboxModeChanged(selection=selection))
        return True
