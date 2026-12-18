"""Budget plugin composition."""

from personal_agent.application.conversation.budget_plugin import (
    BudgetConfig,
    BudgetPlugin,
)
from personal_agent.application.conversation.resource_policy import ResourcePolicy
from personal_agent.kernel.config import Settings
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.workspace_sandbox import WorkspaceSandbox
from personal_agent.plugins.core.session_data.deferred_journal import (
    DeferredConversationJournal,
)
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData


def budget(settings: Settings, config: BudgetConfig, journal: ReadonlySessionData, deliveries: DeferredConversationJournal,
           prompts: PromptCatalog, sandbox: WorkspaceSandbox) -> ResourcePolicy:
    limits = config.restrict(settings.interaction_loop)
    return BudgetPlugin(limits=limits, parallelism=limits.max_concurrency, config=settings.deferred_work,
                        journal=journal, deliveries=deliveries, prompts=prompts, bash_authorization=sandbox.bash_authorization)
