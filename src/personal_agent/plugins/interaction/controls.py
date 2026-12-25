"""Conversation actions shared by the top-level and child drivers."""


from personal_agent.application.conversation.plan_mode_tools import exit_plan_mode_tool
from personal_agent.application.conversation.ports import InteractionArtifactPort
from personal_agent.application.conversation.todo_tools import todo_write_tool
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.orchestration.plugin_api import PluginContribution
from personal_agent.plugins.core.session_data.journal import SessionData
from personal_agent.plugins.core.tools.control_tools import (
    clarification_tool,
    restriction_tool,
)


def todo(artifacts: InteractionArtifactPort,
         journal: SessionData) -> PluginContribution:
    return PluginContribution(controls=(todo_write_tool(artifacts, journal),))


def plan_mode() -> PluginContribution:
    return PluginContribution(controls=(exit_plan_mode_tool(),))


def ask_user() -> PluginContribution:
    return PluginContribution(controls=(clarification_tool,))


def supports_plan(binding: AgentPreset) -> bool:
    return "plan-mode" in binding.plugins and binding.tools.allows_name("exit_plan_mode")


def restrictions(binding: AgentPreset) -> PluginContribution:
    return PluginContribution(controls=(restriction_tool(allow_plan=supports_plan(binding)),))
