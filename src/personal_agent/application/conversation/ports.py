from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Protocol

from personal_agent.application.knowledge.models import ConversationSolidifyResult
from personal_agent.application.knowledge_lifecycle.models import (
    KnowledgeDeleteOperationView,
)
from personal_agent.capabilities.contracts.grants import DelegationGrant
from personal_agent.capabilities.contracts.interaction import (
    InteractionToolCallValidation,
    InteractionToolDefinition,
)
from personal_agent.kernel.contracts.agent import (
    AgentGatewayContext,
    AgentTask,
    ChildAgentRunRecord,
    SubagentProfile,
)
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import (
    ExecutionScope,
    AuthenticatedPrincipal,
)

from .analysis_tasks import TaskHistorySource
from .models import InteractionTrace, PersonalKnowledgeCandidate, PersonalKnowledgeEvidenceSnapshot
from personal_agent.application.artifacts.models import (
    ArtifactTextSnapshot,
    ArtifactResourceItem,
    ArtifactWriteReceipt,
    ArtifactWriteRequest,
)


class ConversationRevisionStore(TaskHistorySource, Protocol):
    def get(self, turn_id: str) -> InteractionTrace | None: ...

    def update(
        self, execution_scope: ExecutionScope, change: Callable[[InteractionTrace], InteractionTrace],
    ) -> InteractionTrace: ...

    def exclusive_run(self, run_ref: str) -> AbstractContextManager[None]: ...


class InteractionToolPort(Protocol):
    def list_interaction_tools(
        self, *, principal: AuthenticatedPrincipal, source_platform: str
    ) -> tuple[InteractionToolDefinition, ...]: ...

    def validate_interaction_call(
        self,
        name: str,
        arguments: dict[str, object],
    ) -> InteractionToolCallValidation: ...

    def validate_workflow_call(
        self,
        name: str,
        arguments: dict[str, object],
    ) -> InteractionToolCallValidation: ...

    def interaction_call_is_safe_for_concurrency(self, name: str) -> bool: ...

    def interaction_call_is_mcp_write(self, name: str) -> bool: ...

    def invoke_interaction(
        self,
        name: str,
        arguments: dict[str, object],
        *,
        execution_scope: ExecutionScope,
        tool_call_id: str,
        source_platform: str,
        allowed_resource_refs: tuple[ResourceRef, ...] = (),
        accepted_request_digest: str | None = None,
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


class InteractionAgentPort(Protocol):
    def interaction_profiles(
        self, *, principal: AuthenticatedPrincipal, source_platform: str
    ) -> tuple[SubagentProfile, ...]: ...

    def profile(self, agent_id: str) -> SubagentProfile | None: ...

    def submit(
        self,
        agent_id: str,
        task: AgentTask,
        context: AgentGatewayContext,
        grant: DelegationGrant,
        *,
        submission_key: str,
    ) -> ChildAgentRunRecord: ...

    def poll(
        self,
        agent_run_id: str,
        context: AgentGatewayContext,
    ) -> ChildAgentRunRecord: ...

    def cancel(
        self,
        agent_run_id: str,
        context: AgentGatewayContext,
    ) -> ChildAgentRunRecord: ...

    def timeout(
        self,
        agent_run_id: str,
        context: AgentGatewayContext,
    ) -> ChildAgentRunRecord: ...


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


class ConversationKnowledgeWriter(Protocol):
    def solidify_conversation(
        self,
        messages: list[dict[str, str]],
        *,
        user_id: str,
        owner_id: str,
    ) -> ConversationSolidifyResult: ...


class ConversationKnowledgeReadPort(Protocol):
    def list_personal_knowledge(
        self,
        *,
        owner_id: str,
        user_id: str,
        limit: int,
    ) -> tuple[PersonalKnowledgeCandidate, ...]: ...

    def select_personal_evidence(
        self,
        *,
        question: str,
        owner_id: str,
        user_id: str,
        limit: int,
    ) -> PersonalKnowledgeEvidenceSnapshot: ...


class ConversationKnowledgeLifecyclePort(Protocol):
    def prepare_delete(
        self,
        *,
        owner_id: str,
        user_id: str,
        target_note_id: str,
        reason: str,
        idempotency_key: str,
    ) -> KnowledgeDeleteOperationView: ...

    def get_delete(
        self,
        command_id: str,
        *,
        user_id: str,
    ) -> KnowledgeDeleteOperationView | None: ...


__all__ = [
    "ConversationKnowledgeLifecyclePort",
    "ConversationKnowledgeWriter",
    "ConversationKnowledgeReadPort",
    "InteractionAgentPort",
    "InteractionArtifactPort",
    "InteractionToolPort",
]
