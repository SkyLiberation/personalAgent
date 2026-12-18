from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Protocol

from personal_agent.application.artifacts.models import (
    ArtifactResourceItem,
    ArtifactTextSnapshot,
    ArtifactWriteReceipt,
    ArtifactWriteRequest,
)
from personal_agent.capabilities.contracts.interaction import (
    InteractionToolCall,
    InteractionToolCallValidation,
    InteractionToolDefinition,
    InteractionToolResult,
)
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope
from personal_agent.kernel.contracts.tool_runtime import ApprovedToolDispatch

from .analysis_tasks import TaskHistorySource
from .models import InteractionTrace


class ConversationRevisionStore(TaskHistorySource, Protocol):
    def update(
        self, execution_scope: ExecutionScope, change: Callable[[InteractionTrace], InteractionTrace],
    ) -> InteractionTrace: ...

    def update_execution(
        self, scope: ExecutionScope, change: Callable[[InteractionTrace], InteractionTrace],
    ) -> None: ...

    def exclusive_run(self, run_ref: str) -> AbstractContextManager[None]: ...


class InteractionToolPort(Protocol):
    def list_interaction_tools(
        self, *, principal: AuthenticatedPrincipal, source_platform: str
    ) -> tuple[InteractionToolDefinition, ...]: ...

    def validate_interaction_call(self, call: InteractionToolCall) -> InteractionToolCallValidation: ...

    def invoke_interaction(
        self, call: InteractionToolCall, *,
        allowed_resource_refs: tuple[ResourceRef, ...],
        accepted_request_digest: str | None = None,
        approval: ApprovedToolDispatch | None = None,
    ) -> InteractionToolResult: ...


class InteractionArtifactPort(Protocol):
    def write_tool_output(
        self, *, execution_scope: ExecutionScope, capability_id: str, content: str,
    ) -> ResourceRef: ...

    def write_draft(
        self, *, execution_scope: ExecutionScope, tool_call_id: str,
        request: ArtifactWriteRequest, allowed_resource_refs: tuple[ResourceRef, ...],
    ) -> ArtifactWriteReceipt: ...

    def recover_draft(
        self,
        *,
        execution_scope: ExecutionScope,
        tool_call_id: str,
        request: ArtifactWriteRequest,
        allowed_resource_refs: tuple[ResourceRef, ...],
    ) -> ArtifactWriteReceipt | None: ...

    def read_snapshot(
        self,
        resource_ref: ResourceRef,
        *,
        principal: AuthenticatedPrincipal,
        owner: AuthenticatedPrincipal,
    ) -> ArtifactTextSnapshot: ...

    def resource_item(
        self,
        resource_ref: ResourceRef,
        *,
        principal: AuthenticatedPrincipal,
        owner: AuthenticatedPrincipal,
    ) -> ArtifactResourceItem: ...

    def read_text(
        self,
        resource_ref: ResourceRef,
        *,
        principal: AuthenticatedPrincipal,
        owner: AuthenticatedPrincipal,
    ) -> str: ...

    def write_generated(
        self,
        *,
        owner: AuthenticatedPrincipal,
        execution_scope: ExecutionScope,
        producer_key: str,
        producer_ref: str,
        kind: str,
        content: str,
        content_digest: str,
        source_artifact_refs: tuple[ResourceRef, ...],
        evidence_refs: tuple[str, ...],
        limitations: tuple[str, ...] = (),
    ) -> ResourceRef: ...


__all__ = [
    "InteractionArtifactPort",
    "InteractionToolPort",
]
