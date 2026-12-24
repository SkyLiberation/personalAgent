"""Preset grants shared by board deployment and task tool registration."""

from personal_agent.application.conversation.models import ChildToolScope
from personal_agent.kernel.contracts.tool import AgentPreset


def board_enabled(preset: AgentPreset) -> bool:
    return "tool-agent-team" in preset.plugins and preset.tools.enables("agent_teams")


def allows_child(scope: ChildToolScope, _name: str, _args: object) -> bool:
    # A named child may serve roots with different task-board grants.
    return board_enabled(scope.parent_preset)
