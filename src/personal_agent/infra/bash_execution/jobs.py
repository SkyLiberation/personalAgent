"""Persist Bash job dispatch, cancellation, and result delivery independently of a Conversation writer."""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from personal_agent.application.bash_execution.models import (
    BashExecutionReceipt, BashJobRecord, BashJobSource, Digest,
)


class SqliteBashBackgroundJobs:
    def __init__(self, database: Path) -> None:
        self._database = database.resolve()
        self._database.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS bash_job (command_digest TEXT PRIMARY KEY, record TEXT NOT NULL)")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._database)
        db.execute("PRAGMA synchronous=FULL")
        return db

    @staticmethod
    def _get(db: sqlite3.Connection, command_digest: Digest) -> BashJobRecord | None:
        row = db.execute("SELECT record FROM bash_job WHERE command_digest = ?", (command_digest,)).fetchone()
        return BashJobRecord.model_validate_json(row[0]) if row else None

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
            record = BashJobRecord(source=source)
            db.execute("INSERT INTO bash_job VALUES (?, ?)", (source.command_digest, record.model_dump_json()))

    def pending(self) -> tuple[BashJobRecord, ...]:
        with closing(self._connect()) as db:
            rows = db.execute("""
                SELECT record FROM bash_job
                WHERE json_extract(record, '$.admission') <> 'rejected'
                  AND (json_extract(record, '$.receipt.status') IS NULL
                       OR json_extract(record, '$.receipt.status') = 'unknown'
                       OR json_extract(record, '$.result_version') > json_extract(record, '$.delivered_version'))
                ORDER BY rowid
            """)
            return tuple(BashJobRecord.model_validate_json(row[0]) for row in rows)

    def _update(self, command_digest: Digest, change: Callable[[BashJobRecord], BashJobRecord]) -> BashJobRecord:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = self._get(db, command_digest)
            if previous is None:
                raise ValueError("Bash job has no registered command")
            updated = change(previous)
            if updated != previous:
                db.execute("UPDATE bash_job SET record = ? WHERE command_digest = ?",
                           (updated.model_dump_json(), command_digest))
            return updated

    def admit(self, command_digest: Digest, reserve: Callable[[], bool]) -> BashJobRecord:
        def change(record: BashJobRecord) -> BashJobRecord:
            if record.admission != "pending":
                return record
            return record.model_copy(update={"admission": "accepted" if reserve() else "rejected"})

        return self._update(command_digest, change)

    def claim_dispatch(self, command_digest: Digest) -> BashJobRecord:
        def change(record: BashJobRecord) -> BashJobRecord:
            if record.admission != "accepted" or record.dispatched or record.receipt is not None:
                raise ValueError("Bash job cannot claim another dispatch")
            return record if record.cancel_requested else record.model_copy(update={"dispatched": True})

        return self._update(command_digest, change)

    def request_cancel(self, command_digest: Digest) -> BashJobRecord:
        return self._update(command_digest, lambda record: (
            record.model_copy(update={"cancel_requested": True}) if record.receipt is None else record
        ))

    def settle(self, command_digest: Digest, receipt: BashExecutionReceipt) -> BashJobRecord:
        def change(record: BashJobRecord) -> BashJobRecord:
            if (record.admission != "accepted" or receipt.command_digest != command_digest
                    or receipt.action_id != record.source.action_id):
                raise ValueError("Bash receipt is outside its accepted job")
            if record.receipt == receipt:
                return record
            if record.receipt is not None and (
                record.receipt.status != "unknown" or record.delivered_version != record.result_version
            ):
                raise ValueError("Bash job result cannot be overwritten")
            return record.model_copy(update={"receipt": receipt, "result_version": record.result_version + 1})

        return self._update(command_digest, change)

    def acknowledge(self, command_digest: Digest, version: int) -> None:
        def change(record: BashJobRecord) -> BashJobRecord:
            if version > record.result_version:
                raise ValueError("Bash delivery acknowledges an unpublished result")
            return record.model_copy(update={"delivered_version": max(version, record.delivered_version)})

        self._update(command_digest, change)
