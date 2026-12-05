"""Store only the explicit model selection of an authenticated session."""

import sqlite3

from personal_agent.application.conversation.session_model import SavedSessionModel
from personal_agent.capabilities.contracts.model import ModelSelection


SCHEMA = """
CREATE TABLE IF NOT EXISTS session_model_selection (
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision > 0),
    selection TEXT NOT NULL,
    PRIMARY KEY (tenant_id, user_id, session_id)
) WITHOUT ROWID;
"""

Scope = tuple[str, str, str]


def read(db: sqlite3.Connection, scope: Scope) -> SavedSessionModel:
    row = db.execute("""
        SELECT revision, selection FROM session_model_selection
        WHERE tenant_id=? AND user_id=? AND session_id=?
        """, scope).fetchone()
    if row is None:
        return SavedSessionModel()
    return SavedSessionModel(revision=row[0], selection=ModelSelection.model_validate_json(row[1]))


def write(db: sqlite3.Connection, scope: Scope, selection: SavedSessionModel) -> None:
    if selection.selection is None:
        raise ValueError("only an explicit session model selection can be stored")
    db.execute("""
        INSERT INTO session_model_selection VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(tenant_id, user_id, session_id) DO UPDATE SET
            revision=excluded.revision, selection=excluded.selection
        """, (*scope, selection.revision, selection.selection.model_dump_json()))
