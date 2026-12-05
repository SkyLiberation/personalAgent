"""Capability contracts.

Capabilities describe what a bounded action may consider before concrete
execution. They are deliberately separate from Gateway governance:
capability scoping answers "what can this action consider"; gateways answer
"may this concrete invocation run, and how is it audited".
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field
from personal_agent.kernel.contracts.resource import (
    OperationScope,
    ResourceSelector,
)
from personal_agent.kernel.contracts.capability_values import (
    AttestationStatus,
    CapabilityKind,
    CapabilityMetadataSource,
    CapabilityOperation,
    CapabilityTrustLevel,
    CredentialMode,
    DataEgressClass,
    FreshnessProfile,
)


class Capability(BaseModel):
    capability_id: str
    kind: CapabilityKind
    provider: str
    local_name: str | None = None
    description: str = ""
    selector: ResourceSelector = Field(default_factory=ResourceSelector)
    operation_scope: OperationScope = Field(default_factory=OperationScope)
    risk_level: str = "low"
    side_effects: tuple[str, ...] = ("none",)
    output_contract: str = Field(min_length=1)
    auth_scope: str = Field(min_length=1)
    trust_level: CapabilityTrustLevel = "external"
    credential_mode: CredentialMode = "delegated_token"
    data_egress_class: DataEgressClass = "content"
    attestation_status: AttestationStatus = "self_claimed"
    freshness_profile: FreshnessProfile = "unknown"
    evidence_contract: str = Field(min_length=1)
    failure_semantics: str = Field(min_length=1)
    metadata_source: CapabilityMetadataSource = "provider"
    metadata_confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    selectable: bool = True
    selectable_only_in_actions: tuple[str, ...] = ()
    provider_priority: int | None = None
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_schema: dict[str, Any] | None = None
    examples: tuple[dict[str, Any], ...] = ()
    definition_revision: int = Field(default=1, ge=1)
    lifecycle: Literal["active", "deprecated", "retired"] = "active"

    @classmethod
    def from_dimensions(cls, **values: Any) -> "Capability":
        semantic_domains = tuple(values.pop("semantic_domains", ()))
        resource_types = tuple(values.pop("resource_types", ()))
        operations = tuple(values.pop("operations", ()))
        side_effects = tuple(values.get("side_effects", ("none",)))
        values["selector"] = ResourceSelector(
            semantic_domains=frozenset(semantic_domains),
            resource_types=frozenset(resource_types),
        )
        values["operation_scope"] = OperationScope(
            operations=frozenset(operations),
            side_effect_class=next((item for item in side_effects if item != "none"), "none"),
        )
        return cls(**values)

    @property
    def semantic_domains(self) -> tuple[str, ...]:
        return tuple(sorted(self.selector.semantic_domains))

    @property
    def resource_types(self) -> tuple[str, ...]:
        return tuple(sorted(self.selector.resource_types))

    @property
    def operations(self) -> tuple[CapabilityOperation, ...]:
        return tuple(sorted(self.operation_scope.operations))  # type: ignore[return-value]


class MCPCapability(Capability):
    kind: CapabilityKind = "mcp_tool"
    output_contract: str = "ToolResult"
    evidence_contract: str = "provider_output"
    failure_semantics: str = "return_typed_failure"
    server_id: str
    remote_tool_name: str
    credential_mode: CredentialMode = "delegated_token"
    data_egress_class: DataEgressClass = "content"


__all__ = [
    "Capability",
    "MCPCapability",
]
