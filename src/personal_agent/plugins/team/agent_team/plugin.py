"""Install one shared task service only when a root can use it."""

from personal_agent.kernel.config import Settings
from personal_agent.orchestration.agent_roles import AgentRoles
from personal_agent.orchestration.plugin_api import Plugin
from personal_agent.plugins.subagent.subagent.members import MemberDirectory
from personal_agent.plugins.team.access import board_enabled

from .infra.sqlite_journal import SqliteTeamJournal
from .service import TeamService


def team_service(settings: Settings, roles: AgentRoles, members: MemberDirectory | None) -> TeamService | None:
    if members is None or not any(map(board_enabled, roles.roots.values())):
        return None
    journal = SqliteTeamJournal(settings.data_dir / "conversation_journal" / "team_tasks.sqlite3")
    return TeamService(journal, members)


PLUGIN = Plugin(host_services=(team_service,))
