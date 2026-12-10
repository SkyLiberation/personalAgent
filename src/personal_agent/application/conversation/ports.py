from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any, Protocol

from personal_agent.kernel.contracts.tool_runtime import ApprovedToolDispatch
from personal_agent.capabilities.contracts.interaction import (
    InteractionToolCallValidation,
    InteractionToolDefinition,
)
from personal_agent.kernel.contracts.background import CompletionNotice, ParentTaskBinding
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.tool import ToolBindingIdentity
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.contracts.tool_result import ToolResultContract
from personal_agent.kernel.contracts.scope import (
    ExecutionScope,
    AuthenticatedPrincipal,
)

from .analysis_tasks import TaskHistorySource
from .deferred_results import DeferredWait
from .models import InteractionTrace
from personal_agent.application.artifacts.models import (
    ArtifactTextSnapshot,
    ArtifactResourceItem,
    ArtifactWriteReceipt,
    ArtifactWriteRequest,
)


class ConversationRevisionStore(TaskHistorySource, Protocol):
    def update(
        self, execution_scope: ExecutionScope, change: Callable[[InteractionTrace], InteractionTrace],
    ) -> InteractionTrace: ...

    def update_execution(
        self, scope: ExecutionScope, change: Callable[[InteractionTrace], InteractionTrace],
    ) -> None: ...

    def exclusive_run(self, run_ref: str) -> AbstractContextManager[None]: ...

    def reportable_deliveries(self, parent: ParentTaskBinding) -> tuple[CompletionNotice, ...]: ...

    def claim_for_step(
        self, scope: ExecutionScope, parent: ParentTaskBinding, notices: tuple[CompletionNotice, ...],
        change: Callable[[InteractionTrace], InteractionTrace],
    ) -> InteractionTrace: ...

    def register_wait(
        self, scope: ExecutionScope, parent: ParentTaskBinding, wait: DeferredWait,
        change: Callable[[InteractionTrace, bool], InteractionTrace],
    ) -> InteractionTrace: ...


class InteractionToolPort(Protocol):
    def list_interaction_tools(
        self, *, principal: AuthenticatedPrincipal, source_platform: str
    ) -> tuple[InteractionToolDefinition, ...]: ...

    def validate_interaction_call(
        self,
        name: str,
        arguments: dict[str, object],
        *,
        execution_scope: ExecutionScope,
        origin: ModelToolOrigin,
        source_platform: str,
        expected_binding: ToolBindingIdentity | None = None,
    ) -> InteractionToolCallValidation: ...

    def validate_workflow_call(
        self,
        name: str,
        arguments: dict[str, object],
    ) -> InteractionToolCallValidation: ...

    def interaction_result_contract(
        self, name: str, *, expected_binding: ToolBindingIdentity | None = None,
    ) -> ToolResultContract[Any]: ...

    def invoke_interaction(
        self,
        name: str,
        arguments: dict[str, object],
        *,
        execution_scope: ExecutionScope,
        tool_call_id: str,
        origin: ModelToolOrigin,
        source_platform: str,
        allowed_resource_refs: tuple[ResourceRef, ...] = (),
        accepted_request_digest: str | None = None,
        approval: ApprovedToolDispatch | None = None,
        expected_binding: ToolBindingIdentity | None = None,
    ) -> dict[str, object]: ...

    def invoke_workflow(
        self,
        name: str,
        arguments: dict[str, object],
        *,
        execution_scope: ExecutionScope,
        tool_call_id: str,
        source_platform: str,
    ) -> dict[str, object]: ...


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
