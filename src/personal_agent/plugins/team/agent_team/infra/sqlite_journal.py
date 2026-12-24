"""Append one authoritative task revision and its replayable receipt per mutation."""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from personal_agent.kernel.contracts.derivation import canonical_digest

from ..contracts import BoardScope, TeamTaskSnapshot, TeamTaskView
from ..task_board import TeamTaskBoard


class SqliteTeamJournal:
    def __init__(self, path: Path) -> None:
        self._path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS team_task_revisions (
                board TEXT NOT NULL, task_id TEXT NOT NULL, revision INTEGER NOT NULL,
                action_key TEXT NOT NULL, request_digest TEXT NOT NULL, receipt TEXT NOT NULL,
                PRIMARY KEY (board, task_id, revision), UNIQUE (board, action_key))""")

    @staticmethod
    def _read(db: sqlite3.Connection, board_key: str) -> TeamTaskBoard:
        rows = db.execute(
            """SELECT receipt FROM team_task_revisions AS r
            WHERE board = ? AND revision = (SELECT max(revision) FROM team_task_revisions
                WHERE board = r.board AND task_id = r.task_id)
            ORDER BY CAST(substr(task_id, 6) AS INTEGER)""",
            (board_key,),
        )
        views = (TeamTaskView.model_validate_json(row[0]) for row in rows)
        return TeamTaskBoard(tuple(view.snapshot() for view in views))

    @staticmethod
    def _key(scope: BoardScope) -> str:
        return canonical_digest((scope.principal.tenant_id, scope.principal.user_id, scope.session_id))

    def board(self, scope: BoardScope) -> TeamTaskBoard:
        with closing(sqlite3.connect(self._path)) as db:
            return self._read(db, self._key(scope))

    def commit(
        self,
        scope: BoardScope,
        action_key: str,
        request_digest: str,
        change: Callable[[TeamTaskBoard], TeamTaskSnapshot],
    ) -> TeamTaskView:
        board_key = self._key(scope)
        with closing(sqlite3.connect(self._path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute(
                "SELECT request_digest, receipt FROM team_task_revisions WHERE board=? AND action_key=?",
                (board_key, action_key),
            ).fetchone()
            if prior:
                if prior[0] != request_digest:
                    raise ValueError("同一团队动作不能重绑请求")
                return TeamTaskView.model_validate_json(prior[1])
            board = self._read(db, board_key)
            task = change(board)
            result = board.view(task)
            db.execute(
                "INSERT INTO team_task_revisions VALUES (?, ?, ?, ?, ?, ?)",
                (board_key, task.task_id, task.revision, action_key, request_digest, result.model_dump_json()),
            )
            return result
