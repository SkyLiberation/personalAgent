"""Expose member discovery, waiting and peer delivery within the current parent task."""

from dataclasses import dataclass
from functools import partial

from personal_agent.application.conversation.deferred_runtime import (
    DeferredConversation,
)
from personal_agent.application.conversation.models import ChildToolScope
from personal_agent.application.conversation.team_messaging import TeamInbox
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.deferred_tool_access import DeferredToolAccess
from personal_agent.orchestration.plugin_api import (
    Plugin,
    PluginContribution,
    ToolGroup,
)
from personal_agent.plugins.subagent.subagent.messaging import (
    TeamAccess,
    TeamMessaging,
)
from personal_agent.plugins.subagent.subagent.runtime import SubagentRuntime
from personal_agent.plugins.subagent.tool_subagent_control.members import (
    member_definitions,
)


def member_access(
    settings: Settings,
    runtime: SubagentRuntime,
    inbox: TeamInbox,
    deferred_tools: DeferredToolAccess,
    deferred: DeferredConversation,
) -> TeamAccess | None:
    if not settings.deferred_work.local_agents or not settings.conversation_tools.enables("agent_teams"):
        return None
    return TeamAccess(
        partial(deferred_tools.team_member, parent_for=deferred.parent_for),
        TeamMessaging(runtime, inbox),
    )


@dataclass(frozen=True, slots=True)
class PeerChannel:
    access: TeamAccess | None

    def allows_child(self, scope: ChildToolScope) -> bool:
        parent = scope.parent_preset
        return (
            self.access is not None and "agent-communication" in parent.plugins and parent.tools.enables("agent_teams")
        )


def peer_channel(access: TeamAccess | None, binding: AgentPreset) -> PeerChannel:
    return PeerChannel(access if binding.tools.enables("agent_teams") else None)


def communication_tools(channels: list[PeerChannel], prompts: PromptCatalog) -> PluginContribution:
    (channel,) = channels
    if channel.access is None:
        return PluginContribution()
    members = ToolGroup(
        member_definitions(channel.access, prompts),
        child_grant=lambda scope, _name, _args: channel.allows_child(scope),
    )
    return PluginContribution(tools=(members,))


PLUGIN = Plugin(communication_tools, host_services=(member_access,), services=(peer_channel,))
