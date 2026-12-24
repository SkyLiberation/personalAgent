"""Grant board tools per preset and contribute their collaboration policy."""

from personal_agent.application.conversation.deferred_results import AWAIT_RESULTS
from personal_agent.application.conversation.tools.collaboration import (
    CollaborationPolicy,
)
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.plugin_api import (
    Plugin,
    PluginContribution,
    ToolGroup,
)
from personal_agent.plugins.team.access import allows_child, board_enabled
from personal_agent.plugins.team.agent_team.service import TeamService

from .tools import team_definitions


def team_policy() -> CollaborationPolicy:
    return CollaborationPolicy(
        frozenset({"team_task_list", "team_task_create", "team_task_update", AWAIT_RESULTS, "wait_agent"}),
        "conversation.team.policy",
    )


def team_tools(team: TeamService | None, binding: AgentPreset, prompts: PromptCatalog) -> PluginContribution:
    if team is None or not board_enabled(binding):
        return PluginContribution()
    return PluginContribution(tools=(ToolGroup(team_definitions(team, prompts), child_grant=allows_child),))


PLUGIN = Plugin(team_tools, services=(team_policy,))
