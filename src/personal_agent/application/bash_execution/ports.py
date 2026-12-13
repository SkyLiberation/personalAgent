"""Artifact, canonical Conversation journal and isolated process boundaries."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from personal_agent.application.artifacts.models import ArtifactResourceItem
from personal_agent.kernel.contracts.background import (
    CompletionNotice,
    DeferredWorkRef,
    ParentTaskBinding,
)
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
    SessionId,
)

from .models import (
    BashBackendOutcome,
    BashExecSpec,
    BashExecutionCommand,
    BashExecutionFact,
    BashExecutionReceipt,
    BashInputIdentity,
    BashJobAccepted,
    BashJobPage,
    BashJobRecord,
    BashJobSource,
    BashJobStatus,
    BashJournalView,
    Digest,
)

if TYPE_CHECKING:
    from personal_agent.application.artifacts.service import StoredArtifact

BashInputLocator = Callable[[BashInputIdentity], Path]


class BashSessionPort(Protocol):
    def has_unsettled_execution(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> bool: ...
    def close_session(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None: ...
    def close_persistent(self) -> None: ...


class BashArtifactPort(Protocol):
    def read_upload(
        self,
        resource_ref: ResourceRef,
        *,
        principal: AuthenticatedPrincipal,
        owner: AuthenticatedPrincipal,
    ) -> tuple[StoredArtifact, bytes]: ...
    def describe_upload(
        self,
        resource_ref: ResourceRef,
        *,
        principal: AuthenticatedPrincipal,
        owner: AuthenticatedPrincipal,
    ) -> ArtifactResourceItem: ...
    def locate_upload(
        self,
        resource_ref: ResourceRef,
        *,
        principal: AuthenticatedPrincipal,
        owner: AuthenticatedPrincipal,
    ) -> tuple[ArtifactResourceItem, Path]: ...
    def publish_machine(
        self,
        *,
        execution_scope: ExecutionScope,
        producer_key: str,
        producer_ref: str,
        filename: str,
        content_type: str,
        file_bytes: bytes,
        kind: str,
        source_artifact_refs: tuple[ResourceRef, ...] = (),
        evidence_refs: tuple[str, ...] = (),
        limitations: tuple[str, ...] = (),
    ) -> ResourceRef: ...


class BashJournalPort(Protocol):
    def load_bash_execution(
        self, *, execution_scope: ExecutionScope, action_id: str, request_digest: str,
        retain_task_workspace: bool = False,
    ) -> BashJournalView: ...
    def bind_bash_command(
        self,
        *,
        execution_scope: ExecutionScope,
        action_id: str,
        command: BashExecutionCommand,
    ) -> None: ...
    def record_bash_execution(
        self,
        *,
        execution_scope: ExecutionScope,
        action_id: str,
        fact: BashExecutionFact,
    ) -> None: ...
    def record_bash_result(
        self,
        *,
        execution_scope: ExecutionScope,
        action_id: str,
        receipt: BashExecutionReceipt,
    ) -> None: ...


class BashExecutionPort(Protocol):
    @property
    def available(self) -> bool: ...

    def execute(
        self, command: BashExecSpec, locate_input: BashInputLocator, *, run_deadline_at: datetime,
    ) -> BashBackendOutcome: ...
    def reconcile(self, command: BashExecSpec) -> BashBackendOutcome: ...


@runtime_checkable
class BashBackgroundExecutionPort(BashExecutionPort, Protocol):
    def background_claim(self, command: BashExecSpec) -> AbstractContextManager[bool]: ...

    def execute_background(
        self, command: BashExecSpec, locate_input: BashInputLocator, *,
        run_deadline_at: datetime, cancellation_requested: Callable[[], bool], on_started: Callable[[], None],
    ) -> BashBackendOutcome: ...


class BashJobSubmission(Protocol):
    def parent_for(self, scope: ExecutionScope) -> ParentTaskBinding: ...
    def deadline_for(self, parent: ParentTaskBinding) -> datetime: ...
    def register(self, command: BashExecutionCommand) -> BashJobAccepted: ...


class JobControls(Protocol):
    def output(self, work: DeferredWorkRef, scope: ExecutionScope) -> BashJobStatus: ...
    def kill(self, work: DeferredWorkRef, scope: ExecutionScope) -> BashJobStatus: ...
    def list(self, scope: ExecutionScope, *, limit: int, cursor: int | None) -> BashJobPage: ...


class BashBackgroundJobPort(Protocol):
    def register(self, source: BashJobSource) -> None: ...
    def admission_lock(self, command_digest: Digest) -> AbstractContextManager[None]: ...
    def admit(self, command_digest: Digest, *, accepted: bool) -> BashJobRecord: ...
    def get(self, command_digest: Digest) -> BashJobRecord | None: ...
    def execution_candidates(self) -> tuple[BashJobRecord, ...]: ...
    def pending_deliveries(self, *, limit: int) -> tuple[CompletionNotice, ...]: ...
    def list_jobs(
        self, *, principal: AuthenticatedPrincipal, session_id: SessionId, limit: int, cursor: int | None,
    ) -> tuple[BashJobRecord, ...]: ...
    def claim_dispatch(self, command_digest: Digest, *, capacity: int) -> BashJobRecord: ...
    def mark_started(self, command_digest: Digest) -> None: ...
    def request_cancel(self, command_digest: Digest) -> BashJobRecord: ...
    def settle(
        self, command_digest: Digest, receipt: BashExecutionReceipt, *,
        notice_for: Callable[[BashJobRecord, int], CompletionNotice],
    ) -> None: ...
    def acknowledge(self, command_digest: Digest, version: int) -> None: ...
