"""Deploy the board service separately from its preset-specific tools."""

from personal_agent.application.agent_team import AgentTeam
from personal_agent.application.conversation.deferred_results import AWAIT_RESULTS
from personal_agent.application.conversation.models import ChildToolScope
from personal_agent.infra.storage.sqlite_team_tasks import SqliteTeamTasks
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.agent_roles import AgentRoles
from personal_agent.orchestration.plugin_api import (
    Plugin,
    PluginContribution,
    ToolGroup,
)
from personal_agent.plugins.subagent.agent_team.tools import team_definitions
from personal_agent.plugins.subagent.subagent.messaging import TeamAccess
from personal_agent.plugins.subagent.tool_subagent.guidance import MemberPolicy


def _enabled(binding: AgentPreset) -> bool:
    return "tool-agent-team" in binding.plugins and binding.tools.enables("agent_teams")


def agent_team(settings: Settings, roles: AgentRoles, access: TeamAccess | None) -> AgentTeam | None:
    if access is None or not any(map(_enabled, roles.roots.values())):
        return None
    journal = SqliteTeamTasks(settings.data_dir / "conversation_journal" / "team_tasks.sqlite3")
    return AgentTeam(journal, access.member_for, access.messaging.require_member)


def team_policy() -> MemberPolicy:
    return MemberPolicy(
        frozenset({"team_task_list", "team_task_create", "team_task_update", AWAIT_RESULTS, "wait_agent"}),
        "conversation.team.policy",
    )


def team_tools(team: AgentTeam | None, binding: AgentPreset, prompts: PromptCatalog) -> PluginContribution:
    if team is None or not _enabled(binding):
        return PluginContribution()

    def child_grant(scope: ChildToolScope, _name: str, _args: object) -> bool:
        # A named child can serve multiple roots with different board access.
        return _enabled(scope.parent_preset)

    return PluginContribution(tools=(ToolGroup(team_definitions(team, prompts), child_grant=child_grant),))


PLUGIN = Plugin(host_services=(agent_team,))
TOOLS = Plugin(team_tools, services=(team_policy,))
