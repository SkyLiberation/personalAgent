"""Contribute discovery, inbox waiting and the optional peer channel."""

from personal_agent.application.conversation.team_messaging import TeamInbox
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.plugin_api import (
    Plugin,
    PluginContribution,
    ToolGroup,
)
from personal_agent.plugins.subagent.subagent.members import MemberDirectory

from .channel import MemberMessaging, PeerChannel
from .members import member_definitions


def peer_channel(directory: MemberDirectory | None, inbox: TeamInbox, binding: AgentPreset) -> PeerChannel:
    if directory is None or not binding.tools.enables("agent_teams"):
        return PeerChannel(None)
    return PeerChannel(MemberMessaging(directory, inbox))


def communication_tools(channels: list[PeerChannel], prompts: PromptCatalog) -> PluginContribution:
    (channel,) = channels
    if channel.messaging is None:
        return PluginContribution()
    members = ToolGroup(
        member_definitions(channel.messaging, prompts),
        child_grant=lambda scope, _name, _args: channel.allows_child(scope),
    )
    return PluginContribution(tools=(members,))


PLUGIN = Plugin(communication_tools, services=(peer_channel,))
