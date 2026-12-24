"""Disposable projection checkpoints. Each session has an independent replacement file."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import BaseModel, ConfigDict

from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.plugins.session.session_projection.cache import (
    Checkpoint,
    ProjectionHead,
)

from .log import JsonlSessionLogs


class _Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    identity: str
    rows: tuple[Checkpoint, ...]
    checksum: str


class FileProjectionCache:
    def __init__(self, logs: JsonlSessionLogs) -> None:
        self._logs = logs

    def _path(self, head: ProjectionHead) -> Path:
        return self._logs.root / "projections" / (canonical_digest(head.identity) + ".json")

    def _read(self, head: ProjectionHead) -> tuple[Checkpoint, ...]:
        try:
            snapshot = _Snapshot.model_validate_json(self._path(head).read_bytes())
        except (FileNotFoundError, ValueError):
            return ()
        if snapshot.identity != head.identity or snapshot.checksum != canonical_digest((head.identity, snapshot.rows)):
            return ()
        return snapshot.rows

    def load(self, head: ProjectionHead, keys: tuple[str, ...]) -> tuple[Checkpoint, ...]:
        return tuple(row for row in self._read(head) if row.key in keys)

    def save(self, head: ProjectionHead, rows: tuple[Checkpoint, ...]) -> None:
        path = self._path(head)
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._logs.guard((canonical_digest(("projection", head.identity)),)):
            current = {row.key: row for row in self._read(head)}
            for row in rows:
                if row.key not in current or current[row.key].through <= row.through:
                    current[row.key] = row
            merged = tuple(current.values())
            snapshot = _Snapshot(identity=head.identity, rows=merged, checksum=canonical_digest((head.identity, merged)))
            with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
                temp.write(snapshot.model_dump_json().encode())
            try:
                os.replace(temp.name, path)
            finally:
                Path(temp.name).unlink(missing_ok=True)
