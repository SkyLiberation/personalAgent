"""Run accepted Bash jobs in a bounded pool and forward committed result versions."""

import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from threading import Event, Thread
from time import monotonic
from typing import Literal

from personal_agent.kernel.contracts.background import (
    CompletionNotice,
    DeferredWorkRef,
    ParentTaskBinding,
)
from personal_agent.kernel.contracts.scope import ExecutionScope

from .models import (
    BASH_JOB_LIST_MAX_LIMIT,
    BashBackendOutcome,
    BashExecutionCommand,
    BashExecutionFact,
    BashExecutionProfile,
    BashExecutionReceipt,
    BashInputIdentity,
    BashJobAccepted,
    BashJobOperation,
    BashJobPage,
    BashJobRecord,
    BashJobSource,
    BashJobStatus,
    BashJobSummary,
)
from .ports import BashArtifactPort, BashBackgroundExecutionPort, BashBackgroundJobPort

BASH_EXECUTION_BACKGROUND_FORBIDDEN_TEXT = 'The current task cannot access this background Bash job.'

BASH_EXECUTION_BACKGROUND_DENIED_TEXT = 'No background Bash job slot is available for the current task.'


logger = logging.getLogger(__name__)
_SCAN_INTERVAL_SECONDS = 0.5
_DELIVERY_BATCH_SIZE = 32
_RECONCILE_INTERVAL_SECONDS = 5


class BashBackgroundJobs:
    def __init__(
        self, *, jobs: BashBackgroundJobPort, execution: BashBackgroundExecutionPort,
        profile: BashExecutionProfile, artifacts: BashArtifactPort,
        parent_for: Callable[[ExecutionScope], ParentTaskBinding],
        deadline_for: Callable[[ParentTaskBinding], datetime],
        load: Callable[[BashJobSource], BashExecutionCommand],
        publish: Callable[[BashExecutionCommand, BashBackendOutcome], BashExecutionReceipt],
        locate_input: Callable[[BashInputIdentity, ExecutionScope], Path],
        reserve: Callable[[ParentTaskBinding, DeferredWorkRef], bool],
        enqueue: Callable[[CompletionNotice], object], clock: Callable[[], datetime],
        is_parent_closed: Callable[[ParentTaskBinding], bool] | None,
        authorize: Callable[[ExecutionScope, ParentTaskBinding, DeferredWorkRef, BashJobOperation], bool] | None,
        max_workers: int,
    ) -> None:
        if (not profile.allow_background or profile.persistent_bash or profile.workspace is not None
                or profile.task_workspace or not isinstance(execution, BashBackgroundExecutionPort)
                or max_workers < 1):
            raise ValueError("Background Bash requires a controllable executor and durable delivery")
        self._principal = profile.authorized_principal
        self._artifacts = artifacts
        self._parent_for = parent_for
        self.deadline_for = deadline_for
        self._jobs = jobs
        self._execution = execution
        self._load = load
        self._publish = publish
        self._locate_input = locate_input
        self._reserve = reserve
        self._enqueue = enqueue
        self._clock = clock
        self._is_parent_closed = is_parent_closed
        self._authorize = authorize
        self._max_workers = max_workers
        self._scan_wake = Event()
        self._scanner_stop = Event()
        self._delivery_wake = Event()
        self._transmitter_stop = Event()
        self._scanner: Thread | None = None
        self._transmitter: Thread | None = None

    def start(self) -> None:
        if self._scanner is not None:
            return
        self._scanner_stop.clear()
        self._transmitter_stop.clear()
        self._scanner = Thread(target=self._scan, name="bash-job-scanner", daemon=True)
        self._transmitter = Thread(target=self._transmit, name="bash-job-transmitter", daemon=True)
        self._transmitter.start()
        self._scanner.start()

    def stop(self) -> None:
        if self._scanner is None or self._transmitter is None:
            return
        self._scanner_stop.set()
        self._scan_wake.set()
        self._scanner.join()
        # Workers have now stopped or persisted outcomes. Give the transmitter
        # a final pass; a failed delivery remains eligible on restart.
        self._transmitter_stop.set()
        self._delivery_wake.set()
        self._transmitter.join()
        self._scanner = self._transmitter = None

    def parent_for(self, scope: ExecutionScope) -> ParentTaskBinding:
        if scope.principal != self._principal:
            raise PermissionError(BASH_EXECUTION_BACKGROUND_FORBIDDEN_TEXT)
        return self._parent_for(scope)

    def register(self, command: BashExecutionCommand) -> BashJobAccepted:
        source = BashJobSource.from_command(command)
        self._jobs.register(source)
        if self._admit(source).admission != "accepted":
            raise PermissionError(BASH_EXECUTION_BACKGROUND_DENIED_TEXT)
        self._scan_wake.set()
        return BashJobAccepted(job_ref=source.work)

    def _admit(self, source: BashJobSource) -> BashJobRecord:
        record = self._job(source)
        if record.admission != "pending":
            return record
        with self._jobs.admission_lock(source.command_digest):
            record = self._job(source)
            if record.admission != "pending":
                return record
            # Source intent and the idempotent Conversation reservation each
            # commit on its own database before the source records admission.
            accepted = self._reserve(source.parent, source.work)
            return self._jobs.admit(source.command_digest, accepted=accepted)

    def _authorized(self, record: BashJobRecord, scope: ExecutionScope, operation: BashJobOperation) -> bool:
        parent = record.source.parent
        if (record.admission != "accepted" or parent.principal != scope.principal
                or parent.session_id != scope.session_id):
            return False
        if self._authorize is not None:
            return self._authorize(scope, parent, record.source.work, operation)
        return parent.turn_id == scope.turn_id

    def _lookup(self, work: DeferredWorkRef, scope: ExecutionScope, operation: BashJobOperation) -> BashJobRecord:
        self.parent_for(scope)
        record = self._jobs.get(work.id) if work.kind == "job" else None
        if record is None or not self._authorized(record, scope, operation):
            raise PermissionError(BASH_EXECUTION_BACKGROUND_FORBIDDEN_TEXT)
        return record

    def output(self, work: DeferredWorkRef, scope: ExecutionScope) -> BashJobStatus:
        record = self._lookup(work, scope, "output")
        result = BashJobStatus(**self._summary(record).model_dump(), receipt=record.receipt,
                             notice=record.latest.notice if record.latest is not None else None)

        receipt = result.receipt
        if receipt is None:
            return result
        unavailable: list[Literal["stdout", "stderr"]] = []
        principal = scope.principal
        for stream, ref in (("stdout", receipt.stdout_ref), ("stderr", receipt.stderr_ref)):
            if ref is None:
                continue
            try:
                self._artifacts.describe_upload(ref, principal=principal, owner=principal)
            except (OSError, RuntimeError, PermissionError, ValueError):
                unavailable.append(stream)
        if not unavailable:
            return result
        visible_receipt = receipt.model_copy(update={f"{stream}_ref": None for stream in unavailable})
        return result.model_copy(update={"receipt": visible_receipt, "unavailable_outputs": tuple(unavailable)})

    def kill(self, work: DeferredWorkRef, scope: ExecutionScope) -> BashJobStatus:
        record = self._lookup(work, scope, "kill")
        updated = self._jobs.request_cancel(record.source.command_digest)
        self._scan_wake.set()
        return BashJobStatus(**self._summary(updated).model_dump())

    def list(self, scope: ExecutionScope, *, limit: int, cursor: int | None) -> BashJobPage:
        self.parent_for(scope)
        if scope.session_id is None or not 1 <= limit <= BASH_JOB_LIST_MAX_LIMIT or (cursor is not None and cursor < 1):
            raise ValueError("Bash job pagination requires a session and valid bounds")
        visible: list[BashJobRecord] = []
        while True:
            batch = self._jobs.list_jobs(principal=scope.principal, session_id=scope.session_id,
                                         limit=BASH_JOB_LIST_MAX_LIMIT, cursor=cursor)
            visible.extend(record for record in batch if self._authorized(record, scope, "list"))
            if len(visible) > limit:
                return BashJobPage(jobs=tuple(map(self._summary, visible[:limit])), next_cursor=visible[limit - 1].sequence)
            if len(batch) < BASH_JOB_LIST_MAX_LIMIT:
                return BashJobPage(jobs=tuple(map(self._summary, visible)))
            cursor = batch[-1].sequence

    @staticmethod
    def _summary(record: BashJobRecord) -> BashJobSummary:
        latest = record.latest.notice if record.latest is not None else None
        return BashJobSummary(job_ref=record.source.work, origin_turn_id=record.source.origin_turn_id,
                              status=record.status, cancel_requested=record.cancel_requested,
                              result_version=latest.version if latest is not None else None,
                              holds_capacity=latest is not None and latest.holds_capacity)

    def _scan(self) -> None:
        active: dict[str, Future[None]] = {}
        checked: dict[str, float] = {}
        with ThreadPoolExecutor(max_workers=self._max_workers, thread_name_prefix="bash-job") as pool:
            while not self._scanner_stop.is_set():
                self._scan_wake.clear()
                active = {digest: future for digest, future in active.items() if not future.done()}
                now = monotonic()
                checked = {digest: due for digest, due in checked.items() if due > now}
                if len(active) < self._max_workers:
                    try:
                        for candidate in self._jobs.execution_candidates():
                            digest = candidate.source.command_digest
                            if digest not in active and digest not in checked:
                                active[digest] = pool.submit(self._advance, candidate.source)
                                checked[digest] = now + (
                                    _RECONCILE_INTERVAL_SECONDS if candidate.latest is not None else _SCAN_INTERVAL_SECONDS
                                )
                            if len(active) == self._max_workers or self._scanner_stop.is_set():
                                break
                    except Exception:
                        logger.exception("Could not scan pending Bash jobs")
                self._scan_wake.wait(_SCAN_INTERVAL_SECONDS)

    def _advance(self, source: BashJobSource) -> None:
        try:
            if self._scanner_stop.is_set():
                return
            command = self._load(source)
            with self._execution.background_claim(command.execution_spec()) as claimed:
                if claimed:
                    self._execute_claimed(source, command)
        except Exception:
            logger.exception("Could not advance Bash job %s", source.command_digest)

    def _execute_claimed(self, source: BashJobSource, command: BashExecutionCommand) -> None:
        record = self._admit(source)
        if record.admission != "accepted" or (record.receipt is not None and record.receipt.status != "unknown"):
            return
        outcome = self._outcome(command, record)
        if outcome is None or (record.receipt is not None and outcome.execution.status == "unknown"):
            return
        receipt = self._publish(command, outcome)
        self._jobs.settle(source.command_digest, receipt, notice_for=lambda latest, version: self._notice(
            latest, receipt, version=version, holds_capacity=outcome.holds_capacity,
        ))
        self._delivery_wake.set()

    def _outcome(self, command: BashExecutionCommand, record: BashJobRecord) -> BashBackendOutcome | None:
        if record.dispatched:
            return self._execution.reconcile(command.execution_spec())
        source = record.source
        parent = source.parent
        if record.cancel_requested or (self._is_parent_closed is not None and self._is_parent_closed(parent)):
            return self._before_dispatch("cancelled")
        if self._clock() >= source.deadline_at:
            return self._before_dispatch("timed_out")
        # A recovered dispatch can still be reconciled without a runnable provider.
        if self._scanner_stop.is_set() or not self._execution.available:
            return None
        claimed = self._jobs.claim_dispatch(source.command_digest, capacity=self._max_workers)
        if not claimed.dispatched:
            return self._before_dispatch("cancelled") if claimed.cancel_requested else None
        next_parent_check = 0.0

        def cancellation_requested() -> bool:
            nonlocal next_parent_check
            if self._scanner_stop.is_set() or self._job(source).cancel_requested:
                return True
            current = monotonic()
            if self._is_parent_closed is not None and current >= next_parent_check:
                next_parent_check = current + _SCAN_INTERVAL_SECONDS
                return self._is_parent_closed(parent)
            return False

        return self._execution.execute_background(
            command.execution_spec(), lambda item: self._locate_input(item, source.execution_scope),
            run_deadline_at=source.deadline_at, cancellation_requested=cancellation_requested,
            on_started=lambda: self._jobs.mark_started(source.command_digest),
        )

    def _job(self, source: BashJobSource) -> BashJobRecord:
        record = self._jobs.get(source.command_digest)
        if record is None or record.source != source:
            raise ValueError("Bash job lost its original dispatch record")
        return record

    @staticmethod
    def _before_dispatch(status: Literal["cancelled", "timed_out"]) -> BashBackendOutcome:
        return BashBackendOutcome(
            execution=BashExecutionFact(status=status, elapsed_seconds=0, output_available=False,
                                        error_code="cancelled" if status == "cancelled" else "deadline"),
            stdout=b"", stderr=b"",
        )

    def _notice(self, record: BashJobRecord, receipt: BashExecutionReceipt, *, version: int,
                holds_capacity: bool) -> CompletionNotice:
        source = record.source
        summary = 'Background Bash job {job_id} settled with status {status}.'.format(job_id=source.command_digest,
                                       status=receipt.status)
        if receipt.process_exit_code is not None:
            summary += " " + 'Exit code {code}.'.format(code=receipt.process_exit_code)
        refs = tuple(ref for ref in (receipt.input_manifest_ref, receipt.stdout_ref, receipt.stderr_ref) if ref is not None)
        return CompletionNotice(
            work=source.work, parent=source.parent, version=version, summary=summary,
            status=receipt.notice_status,
            resource_refs=refs, source_order=record.sequence,
            suppress_wakeup=record.cancel_requested, holds_capacity=holds_capacity,
        )

    def _transmit(self) -> None:
        while True:
            self._delivery_wake.clear()
            try:
                pending = self._jobs.pending_deliveries(limit=_DELIVERY_BATCH_SIZE)
            except Exception:
                logger.exception("Could not scan pending Bash result versions")
                pending = ()
            for notice in pending:
                try:
                    self._enqueue(notice)
                    self._jobs.acknowledge(notice.work.id, notice.version)
                except Exception:
                    logger.exception("Could not forward Bash job %s version %s", notice.work.id, notice.version)
            if self._transmitter_stop.is_set():
                return
            self._delivery_wake.wait(_SCAN_INTERVAL_SECONDS)
