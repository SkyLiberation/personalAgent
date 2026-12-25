"""Grant board tools per preset and contribute their collaboration policy."""

from personal_agent.application.conversation.deferred_results import AWAIT_RESULTS
from personal_agent.application.conversation.tools.collaboration import (
    CollaborationPolicy,
)
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.contracts.prompt import PromptSpec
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
        PromptSpec('conversation.team.policy', 'v2-en.1', (
            'For teamwork, split independently deliverable outcomes. Start independent work in parallel '
            'with clear write scopes and one integrator for overlaps. Use blocked_by only for real '
            'prerequisites and defer dependent work until ready. Claim and complete tasks at the latest '
            'revision with a verifiable handoff. Readiness does not wake a member. Send a message when '
            'needed. Use list_agents to identify yourself, the lead and recipients. Never message '
            'yourself. Use await_results for specific work and wait_agent for any new input. Avoid board '
            'polling and shell sleeps. The lead should collect required results, inspect changes and '
            'verification evidence, and get independent review when useful before delivery.'
        )),
    )


def team_tools(team: TeamService | None, binding: AgentPreset) -> PluginContribution:
    if team is None or not board_enabled(binding):
        return PluginContribution()
    return PluginContribution(tools=(ToolGroup(team_definitions(team), child_grant=allows_child),))


PLUGIN = Plugin(team_tools, services=(team_policy,))
