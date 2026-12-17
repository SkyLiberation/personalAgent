"""Conversation actions shared by the top-level and child drivers."""

from functools import partial

from personal_agent.application.conversation.control_tools import clarification_tool, restriction_tool
from personal_agent.application.conversation.journal import InMemoryInteractionJournal
from personal_agent.application.conversation.plan_mode_tools import exit_plan_mode_tool
from personal_agent.application.conversation.ports import InteractionArtifactPort
from personal_agent.application.conversation.todo_tools import todo_write_tool
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.prompt_registry import PromptCatalog

from .conversation_tools import PluginContribution


def todo(prompts: PromptCatalog, artifacts: InteractionArtifactPort,
         journal: InMemoryInteractionJournal) -> PluginContribution:
    return PluginContribution(controls=(todo_write_tool(prompts, artifacts, journal),))


def plan_mode(prompts: PromptCatalog) -> PluginContribution:
    return PluginContribution(controls=(exit_plan_mode_tool(prompts),))


def ask_user(prompts: PromptCatalog) -> PluginContribution:
    return PluginContribution(controls=(partial(clarification_tool, prompts),))


def supports_plan(binding: AgentPreset) -> bool:
    return "plan-mode" in binding.plugins and binding.tools.allows_name("exit_plan_mode")


def restrictions(prompts: PromptCatalog, binding: AgentPreset) -> PluginContribution:
    return PluginContribution(controls=(restriction_tool(prompts, allow_plan=supports_plan(binding)),))
