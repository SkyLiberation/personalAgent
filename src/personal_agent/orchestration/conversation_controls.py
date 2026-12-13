"""Conversation actions shared by the top-level and child drivers."""

from functools import partial

from personal_agent.application.conversation.control_tools import clarification_tool, restriction_tool
from personal_agent.application.conversation.plan_mode_tools import exit_plan_mode_tool
from personal_agent.application.conversation.ports import InteractionArtifactPort
from personal_agent.application.conversation.todo_tools import todo_write_tool
from personal_agent.kernel.prompt_registry import PromptCatalog

from .conversation_tools import PluginContribution


def conversation_controls(prompts: PromptCatalog, artifacts: InteractionArtifactPort) -> PluginContribution:
    return PluginContribution(controls=(
        todo_write_tool(prompts, artifacts),
        exit_plan_mode_tool(prompts),
        partial(clarification_tool, prompts),
        restriction_tool(prompts),
    ))
