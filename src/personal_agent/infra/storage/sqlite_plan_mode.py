"""Session-scoped Plan Mode commands awaiting a directly bound user Turn."""

import sqlite3

from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.plan_mode import PlanModeCommand, PlanModeSelection


SCHEMA = """
CREATE TABLE IF NOT EXISTS session_plan_selection (
    sequence INTEGER PRIMARY KEY,
    tenant_id TEXT NOT NULL, user_id TEXT NOT NULL, session_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    command TEXT NOT NULL,
    result TEXT NOT NULL,
    UNIQUE(tenant_id, user_id, session_id, request_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS plan_selection_queue
    ON session_plan_selection(tenant_id, user_id, session_id)
    WHERE json_extract(result, '$.state')='queued';
"""
_SCOPE = "tenant_id=? AND user_id=? AND session_id=?"
Scope = tuple[str, str, str]


def replay(db: sqlite3.Connection, scope: Scope, command: PlanModeCommand) -> PlanModeSelection | None:
    row = db.execute(f"SELECT command,result FROM session_plan_selection WHERE {_SCOPE} AND request_id=?",
                     (*scope, command.client_request_id)).fetchone()
    if row is None:
        return None
    if PlanModeCommand.model_validate_json(row[0]) != command:
        raise ConversationOperationConflict("此规划请求标识已用于其他操作")
    return PlanModeSelection.model_validate_json(row[1])


def queued(db: sqlite3.Connection, scope: Scope) -> PlanModeSelection | None:
    row = db.execute(f"SELECT result FROM session_plan_selection WHERE {_SCOPE} AND json_extract(result, '$.state')='queued'",
                     scope).fetchone()
    return PlanModeSelection.model_validate_json(row[0]) if row else None


def latest_selection(db: sqlite3.Connection, scope: Scope) -> PlanModeSelection | None:
    row = db.execute(f"SELECT result FROM session_plan_selection WHERE {_SCOPE} ORDER BY sequence DESC LIMIT 1",
                     scope).fetchone()
    return PlanModeSelection.model_validate_json(row[0]) if row else None


def record(db: sqlite3.Connection, scope: Scope, command: PlanModeCommand, result: PlanModeSelection) -> None:
    db.execute("""INSERT INTO session_plan_selection(tenant_id,user_id,session_id,request_id,command,result)
                  VALUES(?,?,?,?,?,?)""", (*scope, command.client_request_id, command.model_dump_json(), result.model_dump_json()))


def settle(db: sqlite3.Connection, scope: Scope, result: PlanModeSelection) -> None:
    changed = db.execute(f"""UPDATE session_plan_selection SET result=? WHERE {_SCOPE}
        AND request_id=? AND json_extract(result, '$.state')='queued'""",
        (result.model_dump_json(), *scope, result.client_request_id)).rowcount
    if changed != 1:
        raise ConversationOperationConflict("待领取的规划选择已变化")
