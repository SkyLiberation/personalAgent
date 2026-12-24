from __future__ import annotations

from typing import Literal

from personal_agent.application.artifacts.models import ContentDigest
from personal_agent.application.bash_execution.models import (
    BashArgs,
    BashExecutionCommand,
    BashExecutionFact,
    BashExecutionReceipt,
    BashWorkspaceFile,
)
from personal_agent.application.bash_execution.ports import BashBackgroundJobPort
from personal_agent.application.workspace.sandbox import EffectiveSandboxPolicy
from personal_agent.kernel.contracts.resource import ResourceRef

from .base import Cancelled, Charge, DeferredCharge, ProcessAdmission, ProcessProgress


class AcceptedBashToolRequest(ProcessAdmission):
    tool_name: Literal["bash"] = "bash"
    arguments: BashArgs
    sandbox_policy: EffectiveSandboxPolicy
    workspace_files: tuple[BashWorkspaceFile, ...] = ()
    command: BashExecutionCommand | None = None
    execution: BashExecutionFact | None = None
    receipt: BashExecutionReceipt | None = None

    @property
    def bound_policy(self) -> EffectiveSandboxPolicy:
        return self.sandbox_policy

    @property
    def shared_files(self) -> tuple[ResourceRef, ...]:
        if self.receipt is None:
            return ()
        return tuple(ref for ref in (self.receipt.stdout_ref, self.receipt.stderr_ref) if ref is not None)

    @property
    def published(self) -> tuple[ResourceRef, ...] | None:
        if (receipt := self.receipt) is None:
            return None
        return tuple(ref for ref in (
            receipt.program_ref, receipt.input_manifest_ref, receipt.stdout_ref, receipt.stderr_ref
        ) if ref is not None)

    @property
    def resources(self) -> tuple[ResourceRef, ...]:
        program = (self.command.program.resource_ref,) if self.command else ()
        return (*program, *(self.published or ()))

    @property
    def retain_history(self) -> bool:
        return self.receipt is None

    @property
    def background(self) -> bool:
        return self.command is not None and self.command.background_parent is not None

    def charge(self, cancelled: Cancelled, deferred: DeferredCharge | None) -> Charge | None:
        if (process := self.active_process(cancelled)) is None:
            return None
        if not self.background:
            return process.charge()
        if deferred is None:
            return Charge(process.reserved)
        return deferred(self.command.command_digest, process.reserved)

    @property
    def receipt_status(self) -> str | None:
        return self.receipt.status if self.receipt is not None else None

    @property
    def process(self) -> ProcessProgress | None:
        if self.command is None:
            return None
        fact = self.execution
        return ProcessProgress(
            reserved=self.command.reserved_seconds,
            status=fact.status if fact is not None else None,
            elapsed=fact.elapsed_seconds if fact else None,
        )

    @property
    def can_read_existing(self) -> bool:
        return not self.background and super().can_read_existing

    def unsettled(self, cancelled: Cancelled) -> bool:
        return not self.background and super().unsettled(cancelled)


def job_charges(jobs: BashBackgroundJobPort | None) -> DeferredCharge | None:
    if jobs is None:
        return None

    def charge(digest: ContentDigest, reserved: float) -> Charge | None:
        job = jobs.get(digest)
        if job is not None and job.admission == "rejected":
            return None
        elapsed = job.receipt.elapsed_seconds if job and job.receipt else None
        return Charge(elapsed if elapsed is not None else reserved)

    return charge
