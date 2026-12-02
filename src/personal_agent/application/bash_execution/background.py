"""Drive durably accepted Bash commands and return their committed results."""

from collections.abc import Callable
from datetime import datetime
import logging
from pathlib import Path
from threading import Event, Thread
from time import monotonic
from typing import Literal

from personal_agent.kernel.contracts.background import CompletionNotice, DeferredWorkRef, ParentTaskBinding
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.prompt_registry import PromptCatalog

from .models import (
    BashBackendOutcome, BashExecutionCommand, BashExecutionFact, BashExecutionReceipt, BashInputIdentity,
    BashJobAccepted, BashJobRecord, BashJobSource, BashJobStatus,
)
from .ports import BashBackgroundExecutionPort, BashBackgroundJobPort


logger = logging.getLogger(__name__)


class BashBackgroundJobs:
    def __init__(
        self, *, jobs: BashBackgroundJobPort, execution: BashBackgroundExecutionPort,
        load: Callable[[BashJobSource], BashExecutionCommand],
        publish: Callable[[BashExecutionCommand, BashBackendOutcome], BashExecutionReceipt],
        locate_input: Callable[[BashInputIdentity, ExecutionScope], Path],
        reserve: Callable[[ParentTaskBinding, DeferredWorkRef], bool],
        settle: Callable[[ParentTaskBinding, DeferredWorkRef], None],
        enqueue: Callable[[CompletionNotice], object], prompts: PromptCatalog, clock: Callable[[], datetime],
        is_parent_closed: Callable[[ParentTaskBinding], bool] | None,
    ) -> None:
        self._jobs = jobs
        self._execution = execution
        self._load = load
        self._publish = publish
        self._locate_input = locate_input
        self._reserve = reserve
        self._settle = settle
        self._enqueue = enqueue
        self._prompts = prompts
        self._clock = clock
        self._is_parent_closed = is_parent_closed
        self._wake = Event()
        self._stop = Event()
        self._thread: Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = Thread(target=self._drive, name="bash-background-jobs", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._thread is None:
            return
        self._stop.set()
        self._wake.set()
        self._thread.join()
        self._thread = None

    def register(self, command: BashExecutionCommand) -> BashJobAccepted:
        self._jobs.register(BashJobSource.from_command(command))
        record = self._admit(command)
        if record.admission != "accepted":
            raise PermissionError(self._prompts.render("bash_execution.background.denied"))
        self._wake.set()
        return BashJobAccepted(job_ref=command.job_ref)

    def _admit(self, command: BashExecutionCommand) -> BashJobRecord:
        parent = command.background_parent
        if parent is None:
            raise ValueError("Bash job requires its original parent binding")
        return self._jobs.admit(command.command_digest, lambda: self._reserve(parent, command.job_ref))

    def _authorized_job(self, job_ref: DeferredWorkRef, parent: ParentTaskBinding) -> BashJobRecord:
        record = self._jobs.get(job_ref.id) if job_ref.kind == "job" else None
        if (record is None or record.admission != "accepted"
                or record.source.execution_scope.principal != parent.principal
                or record.source.execution_scope.session_id != parent.session_id
                or self._load(record.source).background_parent != parent):
            raise PermissionError(self._prompts.render("bash_execution.background.forbidden"))
        return record

    def status(self, job_ref: DeferredWorkRef, parent: ParentTaskBinding) -> BashJobStatus:
        return self._status(job_ref, self._authorized_job(job_ref, parent))

    def cancel(self, job_ref: DeferredWorkRef, parent: ParentTaskBinding) -> BashJobStatus:
        self._authorized_job(job_ref, parent)
        record = self._jobs.request_cancel(job_ref.id)
        self._wake.set()
        return self._status(job_ref, record)

    @staticmethod
    def _status(job_ref: DeferredWorkRef, record: BashJobRecord) -> BashJobStatus:
        return BashJobStatus(
            job_ref=job_ref, cancel_requested=record.cancel_requested, receipt=record.receipt,
            status=record.receipt.status if record.receipt is not None else "running" if record.dispatched else "queued",
        )

    def _drive(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            try:
                pending = self._jobs.pending()
            except Exception:
                logger.exception("Could not scan pending Bash jobs")
                pending = ()
            for candidate in pending:
                if self._stop.is_set():
                    return
                try:
                    command = self._load(candidate.source)
                    with self._execution.background_claim(command) as claimed:
                        if claimed:
                            self._advance(command)
                except Exception:
                    logger.exception("Could not advance Bash job %s", candidate.source.command_digest)
            self._wake.wait(0.5)

    def _advance(self, command: BashExecutionCommand) -> None:
        record = self._job(command)
        if record.admission == "pending":
            record = self._admit(command)
        if record.admission != "accepted":
            return
        if record.receipt is not None and record.delivered_version < record.result_version:
            self._deliver(command, record)
            return
        if record.receipt is not None and record.receipt.status != "unknown":
            return
        outcome = self._outcome(command, record)
        if record.receipt is not None and outcome.execution.status == "unknown":
            return
        receipt = self._publish(command, outcome)
        self._deliver(command, self._jobs.settle(command.command_digest, receipt))

    def _outcome(self, command: BashExecutionCommand, record: BashJobRecord) -> BashBackendOutcome:
        if record.dispatched:
            return self._execution.reconcile(command)
        parent = command.background_parent
        if parent is None:
            raise ValueError("Bash job requires its original parent binding")
        if record.cancel_requested or (self._is_parent_closed is not None and self._is_parent_closed(parent)):
            return self._before_dispatch("cancelled")
        if self._clock() >= command.deadline_at:
            return self._before_dispatch("timed_out")
        claimed = self._jobs.claim_dispatch(command.command_digest)
        if not claimed.dispatched:
            return self._before_dispatch("cancelled")
        next_parent_check = 0.0

        def cancellation_requested() -> bool:
            nonlocal next_parent_check
            if self._stop.is_set() or self._job(command).cancel_requested:
                return True
            current = monotonic()
            if self._is_parent_closed is not None and current >= next_parent_check:
                next_parent_check = current + 0.5
                return self._is_parent_closed(parent)
            return False

        return self._execution.execute_background(
            command, lambda item: self._locate_input(item, command.execution_scope),
            run_deadline_at=command.deadline_at, cancellation_requested=cancellation_requested,
        )

    def _job(self, command: BashExecutionCommand) -> BashJobRecord:
        record = self._jobs.get(command.command_digest)
        if record is None:
            raise ValueError("Bash job lost its durable dispatch record")
        return record

    @staticmethod
    def _before_dispatch(status: Literal["cancelled", "timed_out"]) -> BashBackendOutcome:
        return BashBackendOutcome(
            execution=BashExecutionFact(status=status, elapsed_seconds=0, output_available=False,
                                        error_code="cancelled" if status == "cancelled" else "deadline"),
            stdout=b"", stderr=b"",
        )

    def _deliver(self, command: BashExecutionCommand, record: BashJobRecord) -> None:
        parent, receipt = command.background_parent, record.receipt
        if parent is None or receipt is None:
            raise ValueError("A Bash completion notice requires a bound receipt")
        summary = self._prompts.render("bash_execution.background.notice", job_id=command.command_digest,
                                       status=receipt.status)
        if receipt.process_exit_code is not None:
            summary += " " + self._prompts.render("bash_execution.background.exit_code", code=receipt.process_exit_code)
        refs = tuple(ref for ref in (receipt.input_manifest_ref, receipt.stdout_ref, receipt.stderr_ref) if ref is not None)
        self._settle(parent, command.job_ref)
        self._enqueue(CompletionNotice(
            work=command.job_ref, parent=parent, version=record.result_version, summary=summary,
            status="failed" if receipt.status in {"invalid_output", "output_limit"} else receipt.status,
            resource_refs=refs,
        ))
        self._jobs.acknowledge(command.command_digest, record.result_version)
