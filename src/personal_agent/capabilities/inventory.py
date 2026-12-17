"""Derived runtime inventory for registered tools, MCP mappings, and A2A agents.

The inventory is a read-only projection over canonical runtime sources. It is
never persisted and does not claim release trust or live provider health.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from personal_agent.kernel.contracts.tool import ConversationToolProfile


ConfigurationState = Literal["enabled", "disabled"]
DiscoveryState = Literal["discovered", "registered_profile", "not_observed"]
ProviderAvailability = Literal["not_applicable", "not_observed"]
MCPSourceState = Literal["connecting", "ready", "refreshing", "reconnecting", "failed", "waiting_credentials", "closed"]


class _InventoryModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class LocalToolInventoryItem(_InventoryModel):
    tool_name: str
    description: str = ""
    semantic_domains: tuple[str, ...] = ()
    resource_types: tuple[str, ...] = ()
    operations: tuple[str, ...] = ()
    authorization_scope: str = ""
    implementation_present: Literal[True] = True
    exposure: str
    conversation_only: bool = False
    risk_level: str
    input_schema: dict[str, Any]
    configuration_state: ConfigurationState = "enabled"
    provider_availability: ProviderAvailability
    definition_owner: Literal["tool_registry"] = "tool_registry"


class MCPConnectorInventoryItem(_InventoryModel):
    server_id: str
    remote_tool_name: str
    local_tool_name: str
    description: str = ""
    semantic_domains: tuple[str, ...] = ()
    resource_types: tuple[str, ...] = ()
    operations: tuple[str, ...] = ()
    input_schema: dict[str, Any] = Field(default_factory=dict)
    adapter_implemented: Literal[True] = True
    configuration_state: ConfigurationState
    discovery_state: DiscoveryState
    provider_availability: ProviderAvailability = "not_observed"
    remote_definition_owner: Literal["mcp_tools_list"] = "mcp_tools_list"
    host_policy_owner: Literal["mcp_host_config"] = "mcp_host_config"


@dataclass(frozen=True, slots=True)
class MCPSourceStatus:
    server_id: str
    state: MCPSourceState
    discovered_tools: int
    mapped_tools: int
    refresh: Literal["stdio", "http_events", "response_only"]
    last_error: str | None
    cleanup_confirmed: bool
    in_flight: int


class A2AAgentInventoryItem(_InventoryModel):
    agent_id: str
    description: str = ""
    semantic_domains: tuple[str, ...] = ()
    resource_types: tuple[str, ...] = ()
    operations: tuple[str, ...] = ("delegate",)
    implementation_present: bool
    configuration_state: ConfigurationState
    discovery_state: DiscoveryState
    provider_availability: ProviderAvailability = "not_observed"
    protocol: str | None = None
    capability_ids: tuple[str, ...] = ()
    max_runtime_seconds: int | None = Field(default=None, ge=1)
    profile_owner: Literal["agent_gateway_profile"] = "agent_gateway_profile"


class PluginInventory(_InventoryModel):
    name: str
    state: Literal["services_only", "empty", "contributed"]
    tools: tuple[str, ...] = ()
    local_operations: tuple[str, ...] = ()
    controls: int = 0
    hooks: int = 0
    prompt_providers: int = 0
    dynamic_sources: int = 0
    parent_services: bool = False


class PresetInventory(_InventoryModel):
    id: str
    role: Literal["default", "root", "child"]
    plugins: tuple[str, ...]
    contributions: tuple[PluginInventory, ...]
    external_agents: tuple[str, ...]
    children: tuple[str, ...] | None
    tools: ConversationToolProfile
    local_tools: tuple[LocalToolInventoryItem, ...]
    mcp_tools: tuple[str, ...]


class RuntimeCapabilityInventory(_InventoryModel):
    installed_plugins: tuple[str, ...]
    presets: tuple[PresetInventory, ...]
    mcp_connectors: tuple[MCPConnectorInventoryItem, ...]
    mcp_sources: tuple[MCPSourceStatus, ...]
    a2a_agents: tuple[A2AAgentInventoryItem, ...]


__all__ = [
    "A2AAgentInventoryItem",
    "PresetInventory",
    "PluginInventory",
    "LocalToolInventoryItem",
    "MCPConnectorInventoryItem",
    "MCPSourceStatus",
    "RuntimeCapabilityInventory",
]
