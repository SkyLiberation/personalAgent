"""Persist Bash job state, immutable results, and the source delivery cursor."""

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from personal_agent.application.bash_execution.models import (
    BashExecutionReceipt, BashJobCompletion, BashJobRecord, BashJobSource, BashJobState, Digest,
)
from personal_agent.kernel.contracts.background import CompletionNotice
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId


_SCHEMA = """
CREATE TABLE IF NOT EXISTS bash_job (
    sequence INTEGER PRIMARY KEY,
    command_digest TEXT NOT NULL UNIQUE,
    state TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS bash_jobs_by_owner ON bash_job (
    json_extract(state, '$.source.parent.principal.tenant_id'),
    json_extract(state, '$.source.parent.principal.user_id'),
    json_extract(state, '$.source.parent.session_id'),
    sequence
);
CREATE TABLE IF NOT EXISTS bash_job_result (
    command_digest TEXT NOT NULL REFERENCES bash_job(command_digest),
    version INTEGER NOT NULL CHECK (version >= 1),
    completion TEXT NOT NULL,
    PRIMARY KEY (command_digest, version)
);
"""
_LATEST = """
    FROM bash_job AS job
    LEFT JOIN bash_job_result AS result
      ON result.command_digest = job.command_digest
      AND result.version = (SELECT MAX(version) FROM bash_job_result WHERE command_digest = job.command_digest)
"""


class SqliteBashBackgroundJobs:
    def __init__(self, database: Path) -> None:
        self._database = database.resolve()
        self._database.parent.mkdir(parents=True, exist_ok=True)
        self._admission_locks = self._database.with_suffix(".admission-locks")
        with closing(self._connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._database)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        return db

    @contextmanager
    def admission_lock(self, command_digest: Digest) -> Iterator[None]:
        from fcntl import LOCK_EX, flock

        self._admission_locks.mkdir(exist_ok=True)
        with (self._admission_locks / command_digest).open("ab") as claim:
            flock(claim, LOCK_EX)
            yield

    @staticmethod
    def _decode(row: tuple[int, str, str | None]) -> BashJobRecord:
        sequence, state_json, completion_json = row
        state = BashJobState.model_validate_json(state_json)
        latest = BashJobCompletion.model_validate_json(completion_json) if completion_json is not None else None
        return BashJobRecord(**state.model_dump(), sequence=sequence, latest=latest)

    def _get(self, db: sqlite3.Connection, command_digest: Digest) -> BashJobRecord | None:
        row = db.execute(f"SELECT job.sequence, job.state, result.completion {_LATEST} "
                         "WHERE job.command_digest = ?", (command_digest,)).fetchone()
        return self._decode(row) if row else None

    def get(self, command_digest: Digest) -> BashJobRecord | None:
        with closing(self._connect()) as db:
            return self._get(db, command_digest)

    def register(self, source: BashJobSource) -> None:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = self._get(db, source.command_digest)
            if existing is not None:
                if existing.source != source:
                    raise ValueError("Bash job is bound to a different command")
                return
            state = BashJobState(source=source)
            db.execute("INSERT INTO bash_job(command_digest, state) VALUES (?, ?)",
                       (source.command_digest, state.model_dump_json()))

    def execution_candidates(self) -> tuple[BashJobRecord, ...]:
        with closing(self._connect()) as db:
            rows = db.execute(f"""
                SELECT job.sequence, job.state, result.completion {_LATEST}
                WHERE json_extract(job.state, '$.admission') <> 'rejected'
                  AND (result.version IS NULL OR json_extract(result.completion, '$.receipt.status') = 'unknown')
                ORDER BY CASE
                    WHEN json_extract(result.completion, '$.notice.holds_capacity') = 1 THEN 0
                    WHEN result.version IS NULL AND json_extract(job.state, '$.dispatched') = 1 THEN 0
                    WHEN result.version IS NULL THEN 1
                    ELSE 2 END, job.sequence
            """)
            return tuple(self._decode(row) for row in rows)

    def pending_deliveries(self, *, limit: int) -> tuple[CompletionNotice, ...]:
        with closing(self._connect()) as db:
            rows = db.execute("""
                SELECT result.completion FROM bash_job AS job
                JOIN bash_job_result AS result USING (command_digest)
                WHERE result.version = json_extract(job.state, '$.delivered_version') + 1
                ORDER BY job.sequence LIMIT ?
            """, (limit,))
            return tuple(BashJobCompletion.model_validate_json(row[0]).notice for row in rows)

    def list_jobs(
        self, *, principal: AuthenticatedPrincipal, session_id: SessionId, limit: int, cursor: int | None,
    ) -> tuple[BashJobRecord, ...]:
        with closing(self._connect()) as db:
            rows = db.execute(f"""
                SELECT job.sequence, job.state, result.completion {_LATEST}
                WHERE json_extract(job.state, '$.admission') = 'accepted'
                  AND json_extract(job.state, '$.source.parent.principal.tenant_id') = ?
                  AND json_extract(job.state, '$.source.parent.principal.user_id') = ?
                  AND json_extract(job.state, '$.source.parent.session_id') = ?
                  AND (? IS NULL OR job.sequence < ?)
                ORDER BY job.sequence DESC LIMIT ?
            """, (principal.tenant_id, principal.user_id, session_id, cursor, cursor, limit))
            return tuple(self._decode(row) for row in rows)

    def _require(self, db: sqlite3.Connection, command_digest: Digest) -> BashJobRecord:
        record = self._get(db, command_digest)
        if record is None:
            raise ValueError("Bash job has no registered command")
        return record

    @staticmethod
    def _write(db: sqlite3.Connection, record: BashJobRecord, **changes) -> BashJobRecord:
        updated = record.model_copy(update=changes)
        state = BashJobState.model_validate(updated.model_dump(exclude={"sequence", "latest"}))
        db.execute("UPDATE bash_job SET state = ? WHERE command_digest = ?",
                   (state.model_dump_json(), record.source.command_digest))
        return updated

    def admit(self, command_digest: Digest, *, accepted: bool) -> BashJobRecord:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            record = self._require(db, command_digest)
            if record.admission != "pending":
                return record
            return self._write(db, record, admission="accepted" if accepted else "rejected")

    def claim_dispatch(self, command_digest: Digest, *, capacity: int) -> BashJobRecord:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            record = self._require(db, command_digest)
            if record.admission != "accepted" or record.dispatched or record.latest is not None:
                raise ValueError("Bash job cannot claim another dispatch")
            if record.cancel_requested:
                return record
            (occupied,) = db.execute(f"""
                SELECT COUNT(*) {_LATEST}
                WHERE json_extract(job.state, '$.dispatched') = 1
                  AND (result.version IS NULL OR json_extract(result.completion, '$.notice.holds_capacity') = 1)
            """).fetchone()
            return self._write(db, record, dispatched=True) if occupied < capacity else record

    def mark_started(self, command_digest: Digest) -> None:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            record = self._require(db, command_digest)
            if not record.dispatched or record.latest is not None:
                raise ValueError("Bash launch evidence requires an unsettled dispatch")
            if not record.started:
                self._write(db, record, started=True)

    def request_cancel(self, command_digest: Digest) -> BashJobRecord:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            record = self._require(db, command_digest)
            if (record.latest is not None and not record.latest.notice.holds_capacity) or record.cancel_requested:
                return record
            return self._write(db, record, cancel_requested=True)

    def settle(
        self, command_digest: Digest, receipt: BashExecutionReceipt, *,
        notice_for: Callable[[BashJobRecord, int], CompletionNotice],
    ) -> None:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            record = self._require(db, command_digest)
            if (record.admission != "accepted" or receipt.command_digest != command_digest
                    or receipt.action_id != record.source.action_id):
                raise ValueError("Bash receipt is outside its accepted job")
            if record.latest is not None and record.latest.receipt.status != "unknown":
                if record.latest.receipt != receipt:
                    raise ValueError("Bash job result cannot be overwritten")
                return
            if record.latest is not None and receipt.status == "unknown":
                return
            version = record.latest.notice.version + 1 if record.latest is not None else 1
            notice = notice_for(record, version)
            if notice.work != record.source.work or notice.parent != record.source.parent or notice.version != version:
                raise ValueError("Bash job result notice is outside its original source")
            completion = BashJobCompletion(receipt=receipt, notice=notice)
            db.execute("INSERT INTO bash_job_result VALUES (?, ?, ?)",
                       (command_digest, version, completion.model_dump_json()))

    def acknowledge(self, command_digest: Digest, version: int) -> None:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            record = self._require(db, command_digest)
            if version <= record.delivered_version:
                return
            if (version != record.delivered_version + 1 or record.latest is None
                    or version > record.latest.notice.version):
                raise ValueError("Bash delivery acknowledgement is outside its published order")
            self._write(db, record, delivered_version=version)
