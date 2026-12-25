"""Goal tools plugin composition."""

from personal_agent.application.conversation.contributions import ParentServices
from personal_agent.application.conversation.goal_rounds import GoalRounds
from personal_agent.application.conversation.ports import ConversationRevisionStore
from personal_agent.application.conversation.session_goal_tools import SessionGoalTools
from personal_agent.orchestration.goal_host import InstalledGoal
from personal_agent.orchestration.plugin_api import PluginContribution


def goal_tools(goal: InstalledGoal, journal: ConversationRevisionStore) -> PluginContribution:
    if goal.service is None:
        return PluginContribution()
    goals = SessionGoalTools(goal.service, journal)
    capabilities = tuple(("conversation_control", op) for op in goals.capabilities)
    return PluginContribution(
        local=((goals.handler, capabilities),), prompt_providers=(goals.system_guidance(),),
        parent=ParentServices(rounds=GoalRounds(goal.service)),
    )


def goal_commands(goal: InstalledGoal) -> PluginContribution:
    return PluginContribution(parent=ParentServices(goal_commands=goal.service))
