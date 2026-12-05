from __future__ import annotations

from langchain_core.tools import BaseTool

from personal_agent.capabilities.contracts.execution import Capability, MCPCapability
from personal_agent.tools.base import tool_governance


def mcp_capability_from_tool(tool: BaseTool) -> MCPCapability | None:
    payload = (tool.extras or {}).get("mcp_capability")
    return payload if isinstance(payload, MCPCapability) else None


def capability_from_tool(tool: BaseTool) -> Capability:
    mcp_capability = mcp_capability_from_tool(tool)
    if mcp_capability is not None:
        return mcp_capability
    governance = tool_governance(tool)
    semantic_domains, resource_types, operations, provider_priority = _local_tool_capability_shape(
        tool.name,
        _operations_from_tool_governance(governance.side_effects),
    )
    return Capability.from_dimensions(
        capability_id=f"tool:{tool.name}",
        kind="local_tool",
        provider="internal",
        local_name=tool.name,
        description=tool.description or tool.name,
        semantic_domains=semantic_domains,
        resource_types=resource_types,
        operations=operations,
        risk_level=governance.risk_level,
        side_effects=tuple(governance.side_effects),
        auth_scope=governance.permission_scope,
        output_contract="ToolResult",
        trust_level="trusted",
        credential_mode="none",
        data_egress_class="content" if "external_network" in governance.side_effects else "none",
        attestation_status="verified",
        freshness_profile=(
            "near_realtime"
            if "external_network" in governance.side_effects
            else "unknown"
        ),
        metadata_source="system",
        evidence_contract=(
            "mutation_receipt"
            if any(effect.startswith(("write", "delete")) for effect in governance.side_effects)
            else "provider_output"
        ),
        failure_semantics="return_typed_failure",
        input_schema=getattr(tool, "args", {}) if isinstance(getattr(tool, "args", {}), dict) else {},
        provider_priority=provider_priority,
    )


def _operations_from_tool_governance(side_effects: tuple[str, ...]) -> tuple[str, ...]:
    if any(effect.startswith("delete") for effect in side_effects):
        return ("delete",)
    if any(effect.startswith("write") for effect in side_effects):
        return ("create", "update")
    if "external_network" in side_effects:
        return ("search", "read")
    return ("read",)


def _local_tool_capability_shape(
    tool_name: str,
    default_operations: tuple[str, ...],
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], int]:
    shapes: dict[str, tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], int]] = {
        "web_search": (("web", "docs"), ("web_page",), ("search", "read"), 2),
    }
    return shapes.get(
        tool_name,
        (("internal_tool",), ("tool",), default_operations, 5),
    )


__all__ = [
    "capability_from_tool",
    "mcp_capability_from_tool",
]
