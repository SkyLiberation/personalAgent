"""Per-preset pruning service collected by the history plugin."""

from personal_agent.application.conversation.history_tool_pruning import (
    ToolResultPruner,
)
from personal_agent.orchestration.plugin_api import Plugin

from .policy import HeadTailPruner, PruningConfig


def tool_result_pruner(config: PruningConfig) -> ToolResultPruner:
    return HeadTailPruner(config)


PLUGIN = Plugin(services=(tool_result_pruner,), config=PruningConfig, requires=("history",))
