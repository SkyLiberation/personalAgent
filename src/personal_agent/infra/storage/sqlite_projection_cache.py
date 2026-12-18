"""Derived projection state. This file never owns session facts or blocks a journal writer."""

from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3

from personal_agent.plugins.session.session_projection.cache import Checkpoint, ProjectionHead
from personal_agent.kernel.contracts.derivation import canonical_digest


def _digest(identity: str, row: Checkpoint) -> str:
    return canonical_digest((identity, row.key, row.version, row.through, sha256(row.payload).hexdigest()))


class SqliteProjectionCache:
    def __init__(self, root: Path) -> None:
        self._path = root.resolve() / "projections.sqlite3"

    def load(self, head: ProjectionHead, keys: tuple[str, ...]) -> tuple[Checkpoint, ...]:
        if not self._path.exists():
            return ()
        with closing(sqlite3.connect(self._path.as_uri() + "?mode=ro", uri=True, timeout=0)) as db:
            rows = db.execute(f"""
                SELECT name, version, seq, payload, digest FROM projection_checkpoint
                WHERE identity=? AND name IN ({','.join('?' for _ in keys)})
                """, (head.identity, *keys))
            valid = []
            for name, version, seq, payload, digest in rows:
                if not isinstance(payload, bytes) or type(seq) is not int or type(version) is not int:
                    continue
                row = Checkpoint(name, version, seq, payload)
                if _digest(head.identity, row) == digest:
                    valid.append(row)
            return tuple(valid)

    def save(self, head: ProjectionHead, rows: tuple[Checkpoint, ...]) -> None:
        with closing(sqlite3.connect(self._path, timeout=0)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS projection_checkpoint (
                identity TEXT NOT NULL, name TEXT NOT NULL, version INTEGER NOT NULL,
                seq INTEGER NOT NULL, payload BLOB NOT NULL, digest TEXT NOT NULL,
                PRIMARY KEY(identity,name)) WITHOUT ROWID""")
            db.executemany("""INSERT INTO projection_checkpoint VALUES(?,?,?,?,?,?)
                ON CONFLICT(identity,name) DO UPDATE SET version=excluded.version, seq=excluded.seq,
                    payload=excluded.payload, digest=excluded.digest
                WHERE excluded.seq>=projection_checkpoint.seq""",
                ((head.identity, row.key, row.version, row.through, row.payload, _digest(head.identity, row))
                 for row in rows))
