from __future__ import annotations

from collections.abc import Iterable, Mapping

from personal_agent.application.conversation.agent_events import PromptExtension
from personal_agent.agents import AgentGateway
from personal_agent.capabilities.inventory import (
    A2AAgentInventoryItem,
    PluginInventory,
    PresetInventory,
    LocalToolInventoryItem,
    MCPConnectorInventoryItem,
    MCPSourceStatus,
    ProviderAvailability,
    RuntimeCapabilityInventory,
)
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.agent import SubagentProfile
from personal_agent.kernel.contracts.tool import ToolDefinition
from personal_agent.kernel.mcp_names import mcp_tool_name
from personal_agent.tools.mcp_capability import capability_from_tool

from .agent_roles import AgentRoles
from .conversation_tools import PluginContribution
from .tools_plugin import Tools


def _plugin_inventory(
    name: str, value: PluginContribution | None, registered: set[str],
) -> PluginInventory:
    if value is None:
        return PluginInventory(name=name, state="services_only")
    if value == PluginContribution():
        return PluginInventory(name=name, state="empty")
    tools = {tool for group in value.tools for tool in group.names if tool in registered}
    for source in value.sources:
        tools.update(registered.intersection(source.reserved_names))
    return PluginInventory(
        name=name, state="contributed", tools=tuple(sorted(tools)),
        local_operations=tuple(sorted(tool for handler, _ in value.local for tool in handler.tool_names)),
        controls=len(value.controls), hooks=len(value.hooks),
        prompt_providers=sum(isinstance(hook, PromptExtension) for hook in value.hooks),
        dynamic_sources=len(value.sources),
        parent_services=value.parent != PluginContribution().parent,
    )


def _preset_inventory(
    name: str, roles: AgentRoles, tools: Tools, registered_mcp: dict[tuple[str, str], ToolDefinition],
    installed: Mapping[str, PluginContribution], members: tuple[SubagentProfile, ...],
) -> PresetInventory:
    preset = roles.roots.get(name) or roles.children[name]
    local_tools: list[LocalToolInventoryItem] = []
    mcp_tools = []
    for entry in tools.executor.inventory_snapshot():
        tool, adapter = entry.definition, entry.adapter
        binding = tool.binding
        if binding.server_id and binding.remote_name:
            mcp_tools.append(tool.name)
            registered_mcp[(binding.server_id, binding.remote_name)] = tool
            continue
        capability = capability_from_tool(adapter) if adapter is not None else None
        governance = tool.governance
        provider_availability: ProviderAvailability = (
            "not_observed"
            if "external_network" in governance.side_effects
            else "not_applicable"
        )
        local_tools.append(LocalToolInventoryItem(
            tool_name=tool.name,
            description=tool.description,
            semantic_domains=capability.semantic_domains if capability else (),
            resource_types=capability.resource_types if capability else (),
            operations=capability.operations if capability else (governance.business_effect,),
            authorization_scope=governance.permission_scope,
            exposure=governance.exposure,
            conversation_only=tool.conversation_only,
            risk_level=governance.risk_level,
            input_schema=tool.input_schema,
            provider_availability=provider_availability,
        ))

    registered = {item.tool_name for item in local_tools}.union(mcp_tools)
    return PresetInventory(
        contributions=tuple(_plugin_inventory(key, installed.get(key), registered) for key in preset.plugins),
        external_agents=tuple(member.agent_id for member in members if member.protocol != "local"),
        id=preset.id, role="default" if name == roles.default.id else "root" if name in roles.roots else "child",
        plugins=preset.plugins, tools=preset.tools, children=preset.children,
        local_tools=tuple(sorted(local_tools, key=lambda item: item.tool_name)),
        mcp_tools=tuple(sorted(mcp_tools)),
    )


def build_runtime_capability_inventory(
    *, settings: Settings, roles: AgentRoles, tools: Mapping[str, Tools],
    installed: Mapping[str, Mapping[str, PluginContribution]], profiles: Mapping[str, tuple[SubagentProfile, ...]],
    mcp_sources: Iterable[MCPSourceStatus], gateway: AgentGateway | None,
) -> RuntimeCapabilityInventory:
    """Project registration separately from session permissions and provider health."""
    registered_mcp: dict[tuple[str, str], ToolDefinition] = {}
    presets = tuple(
        _preset_inventory(name, roles, preset_tools, registered_mcp, installed[name], profiles.get(name, ()))
        for name, preset_tools in tools.items()
    )
    mcp_config = settings.mcp
    mcp_connectors: list[MCPConnectorInventoryItem] = []
    for server in mcp_config.servers:
        enabled = mcp_config.enabled and server.enabled
        for mapping in server.tools:
            registered = registered_mcp.get((server.server_id, mapping.remote_name))
            local_name = mcp_tool_name(server.server_id, mapping.remote_name)
            mcp_connectors.append(MCPConnectorInventoryItem(
                server_id=server.server_id,
                remote_tool_name=mapping.remote_name,
                local_tool_name=registered.name if registered is not None else local_name,
                description=(
                    registered.description or registered.name
                    if registered is not None
                    else mapping.remote_name
                ),
                semantic_domains=tuple(mapping.semantic_domains or ()),
                resource_types=tuple(mapping.resource_types or ()),
                operations=tuple(mapping.operations or ()),
                input_schema=registered.input_schema if registered is not None else {},
                configuration_state="enabled" if enabled else "disabled",
                discovery_state="discovered" if registered is not None else "not_observed",
            ))

    a2a_agents: list[A2AAgentInventoryItem] = []
    for agent_id in gateway.agent_ids if gateway is not None else ():
        profile = gateway.profile(agent_id)
        a2a_agents.append(A2AAgentInventoryItem(
            agent_id=agent_id,
            description=profile.description if profile is not None else "",
            semantic_domains=(
                tuple(profile.semantic_domains) if profile is not None else ()
            ),
            resource_types=(
                tuple(profile.task_types) if profile is not None else ()
            ),
            implementation_present=True,
            configuration_state="enabled" if profile is not None else "disabled",
            discovery_state=(
                "registered_profile"
                if profile is not None
                else "not_observed"
            ),
            protocol=profile.protocol if profile is not None else None,
            capability_ids=profile.capability_ids if profile is not None else (),
            max_runtime_seconds=(
                profile.max_runtime_seconds if profile is not None else None
            ),
        ))
    return RuntimeCapabilityInventory(
        installed_plugins=settings.profile.installed_plugins, presets=presets,
        mcp_connectors=tuple(sorted(
            mcp_connectors,
            key=lambda item: (item.server_id, item.remote_tool_name),
        )),
        mcp_sources=tuple(sorted(mcp_sources, key=lambda item: item.server_id)),
        a2a_agents=tuple(sorted(a2a_agents, key=lambda item: item.agent_id)),
    )


__all__ = ["build_runtime_capability_inventory"]
