"""Durable session goal changes and goal-round admission in the conversation database."""

from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
import sqlite3

from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.session_goal import (
    GoalRoundSource, GoalScope, GoalToolCall, SessionGoal, SessionGoalError, SessionGoalView,
)
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId, TurnId
from personal_agent.kernel.contracts.background import ParentTaskBinding
from . import sqlite_session_observation as observation


_SCHEMA = """
CREATE TABLE IF NOT EXISTS session_goal_change (
    sequence INTEGER PRIMARY KEY,
    tenant_id TEXT NOT NULL, user_id TEXT NOT NULL, session_id TEXT NOT NULL,
    operation TEXT NOT NULL, result TEXT NOT NULL, creation_command TEXT,
    turn_id TEXT REFERENCES turn(id), call_id TEXT, invocation_id TEXT, request_digest TEXT,
    UNIQUE(turn_id, call_id),
    CHECK ((creation_command IS NOT NULL) = (operation='create' AND turn_id IS NULL))
);
CREATE INDEX IF NOT EXISTS goal_session_history
ON session_goal_change(tenant_id, user_id, session_id, sequence DESC);
CREATE TABLE IF NOT EXISTS session_goal_round (
    goal_id TEXT NOT NULL, revision INTEGER NOT NULL, number INTEGER NOT NULL,
    turn_id TEXT NOT NULL UNIQUE REFERENCES turn(id),
    PRIMARY KEY(goal_id, number)
);
"""

_SCOPE = "tenant_id=? AND user_id=? AND session_id=?"


class _SqliteGoalTransaction:
    def __init__(self, db: sqlite3.Connection, scope: GoalScope, session: observation.SessionAppend | None = None):
        self.db = db
        principal, session_id = scope
        self.scope = (principal.tenant_id, principal.user_id, session_id)
        self._session = session
        self.recorded_view: SessionGoalView | None = None

    def current(self) -> SessionGoal | None:
        row = self.db.execute(
            f"SELECT result FROM session_goal_change WHERE {_SCOPE} ORDER BY sequence DESC LIMIT 1", self.scope,
        ).fetchone()
        if row is None:
            return None
        goal = SessionGoalView.model_validate_json(row[0]).goal
        if goal is None:
            return None
        (count,) = self.db.execute(
            "SELECT COALESCE(MAX(number), 0) FROM session_goal_round WHERE goal_id=?", (goal.id,),
        ).fetchone()
        return goal.model_copy(update={"rounds_started": count})

    def replay(self, call: GoalToolCall) -> SessionGoalView | None:
        row = self.db.execute(
            f"""SELECT invocation_id, request_digest, result FROM session_goal_change
                WHERE {_SCOPE} AND turn_id=? AND call_id=?""", (*self.scope, call.turn_id, call.action_id),
        ).fetchone()
        if row is None:
            return None
        if (row[0], row[1]) != (call.invocation_id, call.digest):
            raise SessionGoalError("GOAL_TOOL_CALL_CONFLICT")
        return SessionGoalView.model_validate_json(row[2])

    def direct_user_turn(self, turn_id: TurnId) -> bool:
        return self.db.execute(
            f"SELECT 1 FROM turn WHERE {_SCOPE} AND id=? AND input_role='user'", (*self.scope, turn_id),
        ).fetchone() is not None

    def definition_turn(self, goal_id: str) -> TurnId | None:
        row = self.db.execute(
            f"""SELECT turn_id FROM session_goal_change WHERE {_SCOPE}
                AND operation IN ('create', 'edit') AND json_extract(result, '$.goal.id')=?
                ORDER BY sequence DESC LIMIT 1""", (*self.scope, goal_id),
        ).fetchone()
        return row[0] if row else None

    def creation_turn(self, goal_id: str) -> TurnId | None:
        row = self.db.execute(
            f"""SELECT turn_id FROM session_goal_change WHERE {_SCOPE}
                AND operation='create' AND json_extract(result, '$.goal.id')=?""", (*self.scope, goal_id),
        ).fetchone()
        return row[0] if row else None

    def creation_command(self, goal_id: str) -> str | None:
        row = self.db.execute(
            f"""SELECT creation_command FROM session_goal_change WHERE {_SCOPE}
                AND operation='create' AND json_extract(result, '$.goal.id')=?""", (*self.scope, goal_id),
        ).fetchone()
        return row[0] if row else None

    def record(self, view: SessionGoalView, operation: str, call: GoalToolCall | None,
               *, creation_command: str | None = None) -> None:
        if self._session is None:
            raise RuntimeError("写入 Goal 需要会话写事务")
        if call and not self.db.execute(
            f"SELECT 1 FROM turn WHERE {_SCOPE} AND id=?", (*self.scope, call.turn_id),
        ).fetchone():
            raise SessionGoalError("GOAL_TOOL_AUTHORITY_REQUIRED")
        identity = (call.turn_id, call.action_id, call.invocation_id, call.digest) if call else (None,) * 4
        self.db.execute(
            """INSERT INTO session_goal_change
               (tenant_id, user_id, session_id, operation, result, creation_command, turn_id, call_id, invocation_id, request_digest)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (*self.scope, operation, view.model_dump_json(), creation_command, *identity),
        )
        self._session.append(observation.goal_change(self.db, self.scope, operation))
        self.recorded_view = view

    def admitted_turn(self, source: GoalRoundSource) -> TurnId | None:
        row = self.db.execute(
            f"""SELECT turn_id FROM session_goal_round JOIN turn ON turn.id=session_goal_round.turn_id
                WHERE {_SCOPE} AND goal_id=? AND revision=? AND session_goal_round.number=?""",
            (*self.scope, source.goal_id, source.revision, source.round_number),
        ).fetchone()
        return row[0] if row else None

    def terminal_turn(self) -> TurnId | None:
        row = self.db.execute(
            f"SELECT operation, turn_id FROM session_goal_change WHERE {_SCOPE} ORDER BY sequence DESC LIMIT 1",
            self.scope,
        ).fetchone()
        return row[1] if row and row[0] in ("complete", "blocked") else None


class SqliteSessionGoalStore:
    def __init__(self, connect: Callable[[], sqlite3.Connection], sessions: observation.SqliteSessionObservation):
        self._sessions = sessions
        with closing(connect()) as db:
            db.executescript(_SCHEMA)

    @contextmanager
    def transaction(self, scope: GoalScope, *, write: bool) -> Iterator[_SqliteGoalTransaction]:
        principal, session_id = scope
        with self._sessions.transaction(write=write) as tx:
            session = tx.session((principal.tenant_id, principal.user_id, session_id)) if write else None
            yield _SqliteGoalTransaction(tx.db, scope, session)


def admit_goal_round(db: sqlite3.Connection, principal: AuthenticatedPrincipal, session_id: SessionId,
                     source: GoalRoundSource, turn_id: TurnId, job_origin: ParentTaskBinding | None,
                     *, session: observation.SessionAppend) -> None:
    """Called immediately after inserting the new Turn, in the same write transaction."""
    tx = _SqliteGoalTransaction(db, (principal, session_id))
    goal = tx.current()
    if (not goal or goal.phase != "active" or goal.rounds_started >= goal.max_goal_rounds
            or source != goal.round_source(goal.rounds_started + 1)):
        raise ConversationOperationConflict("当前 Goal 的目标、修订或轮号已经变化")
    definition = tx.definition_turn(goal.id)
    if job_origin is not None and (job_origin.turn_id != definition or not tx.direct_user_turn(job_origin.turn_id)
            or (job_origin.principal, job_origin.session_id) != (principal, session_id)):
        raise ConversationOperationConflict("Goal 作业来源与当前目标的定义轮不一致")
    db.execute("INSERT INTO session_goal_round(goal_id, revision, number, turn_id) VALUES (?, ?, ?, ?)",
               (source.goal_id, source.revision, source.round_number, turn_id))
    session.append(observation.goal_change(db, tx.scope, "round_started"))
