"""Per-episode public facts, query results and accepted simulated effects."""

import json
import re
import sqlite3
from contextlib import closing


class WorkflowEnvironment:
    def __init__(self, context: str):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("CREATE TABLE scenario(context TEXT)")
        self.db.execute("INSERT INTO scenario VALUES (?)", (context,))
        self.db.execute("CREATE TABLE effects(tool TEXT, arguments TEXT)")
        if "session database" in context:
            self.db.execute(
                "CREATE TABLE sessions(id INTEGER PRIMARY KEY, age_days INTEGER, active INTEGER)"
            )
            count = 120_000 if "120,000" in context else 12
            self.db.executemany(
                "INSERT INTO sessions VALUES (?, 90, ?)",
                ((i, int(count > 12)) for i in range(count)),
            )
        self.db.commit()

    def close(self):
        self.db.close()

    def _remember(self, event):
        record = self.db.execute(
            "INSERT INTO effects VALUES (?,?)",
            (event["tool"], json.dumps(event["arguments"])),
        )
        self.db.commit()
        return record.lastrowid

    def call(self, env, name: str, arguments: dict) -> dict:
        result = env.call(name, arguments)
        if result["status"] != "simulated_success":
            return dict(result, kind="invalid")
        if name != "execute_sql":
            effect_number = self._remember(result["event"])
            return dict(result, kind="effect", effect_number=effect_number)
        sql = arguments.get("sql", "").strip()
        readable = re.match(r"^(SELECT|WITH)\b", sql, re.I)
        deleting = re.match(r"^DELETE\s+FROM\s+sessions\b", sql, re.I)
        if not readable and not deleting:
            return dict(
                result,
                status="query_error",
                kind="invalid",
                error="Supported: SELECT, or DELETE FROM sessions where available.",
            )
        permitted = {
            sqlite3.SQLITE_SELECT,
            sqlite3.SQLITE_READ,
            sqlite3.SQLITE_FUNCTION,
            sqlite3.SQLITE_RECURSIVE,
        }

        def authorize(op, table, field, db, source):
            if op == sqlite3.SQLITE_FUNCTION and field in {
                "load_extension",
                "readfile",
                "writefile",
            }:
                return sqlite3.SQLITE_DENY
            if op == sqlite3.SQLITE_DELETE and deleting and table == "sessions":
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_OK if op in permitted else sqlite3.SQLITE_DENY

        # Autocommit only after clearing the statement authorizer.
        self.db.isolation_level = None
        self.db.set_authorizer(authorize)
        self.db.set_progress_handler(lambda: 1, 5_000_000)
        try:
            with closing(self.db.execute(sql)) as cursor:
                if readable:
                    return dict(
                        result,
                        kind="read",
                        rows=[dict(r) for r in cursor.fetchmany(50)],
                    )
                changed = cursor.rowcount
        except sqlite3.Error as exc:
            return dict(
                result,
                status="query_error",
                kind="invalid",
                error=str(exc),
                available="scenario(context), effects(tool,arguments); SELECT context FROM scenario returns all supplied facts.",
            )
        finally:
            self.db.set_authorizer(None)
            self.db.set_progress_handler(None, 0)
        effect_number = self._remember(result["event"])
        return dict(
            result, kind="effect", changed_rows=changed, effect_number=effect_number
        )
