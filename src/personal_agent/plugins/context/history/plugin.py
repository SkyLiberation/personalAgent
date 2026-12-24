"""History plugin composition."""

from functools import partial

from personal_agent.application.conversation.history_compaction import (
    bind_history_context,
)
from personal_agent.application.conversation.history_tool_pruning import (
    ToolResultPruner,
)
from personal_agent.application.conversation.ports import (
    ConversationRevisionStore,
    InteractionArtifactPort,
)
from personal_agent.capabilities.contracts.model import ModelCatalog
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.plugin_api import Plugin, PluginContribution


def history(journal: ConversationRevisionStore, artifacts: InteractionArtifactPort,
            prompts: PromptCatalog, catalog: ModelCatalog,
            pruners: list[ToolResultPruner]) -> PluginContribution:
    if not catalog.has_fixed_model:
        return PluginContribution()
    (pruner,) = pruners or (None,)
    factory = partial(bind_history_context, journal=journal, artifacts=artifacts, prompts=prompts, pruner=pruner)
    return PluginContribution(context_hooks_factory=factory)


PLUGIN = Plugin(history, collects=(ToolResultPruner,))
