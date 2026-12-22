"""Install the runtime independently of tool grants and concrete execution providers."""

from contextlib import ExitStack

from personal_agent.agents import AgentGateway
from personal_agent.application.conversation.deferred_authorization import (
    DeferredWorkAuthorization,
)
from personal_agent.application.conversation.deferred_runtime import (
    DeferredConversation,
)
from personal_agent.kernel.config import Settings
from personal_agent.orchestration.agent_roles import AgentRoles
from personal_agent.orchestration.deferred_workspace import DeferredWorkspace
from personal_agent.orchestration.plugin_api import Plugin
from personal_agent.plugins.core.session_data.deferred_journal import (
    DeferredConversationJournal,
)

from .contracts import ActivationStore
from .projections import CATALOG, TIMELINE, MemberHistory, Reported, Reserved
from .provider import ProviderRegistry, SubagentProvider
from .runtime import SubagentRuntime
from .scheduler import SubagentScheduler


def registry(
    providers: list[SubagentProvider],
    roles: AgentRoles,
    deferred: DeferredConversation,
    gateway: AgentGateway,
    settings: Settings,
) -> ProviderRegistry:
    return ProviderRegistry(
        providers,
        roles.roots,
        roles.child,
        deferred,
        gateway.authorize_profile,
        local_enabled=settings.deferred_work.local_agents,
    )


def runtime(
    registry: ProviderRegistry,
    store: ActivationStore,
    history: MemberHistory,
    deferred: DeferredConversation,
    authorization: DeferredWorkAuthorization,
    workspace: DeferredWorkspace,
) -> SubagentRuntime:
    return SubagentRuntime(registry, store, history, deferred, authorization, workspace.storage_keys)


def scheduler(
    settings: Settings,
    store: ActivationStore,
    registry: ProviderRegistry,
    runtime: SubagentRuntime,
    journal: DeferredConversationJournal,
    authorization: DeferredWorkAuthorization,
    gateway: AgentGateway,
    workers: ExitStack,
) -> SubagentScheduler | None:
    if not any(registry.profiles.values()) and not (settings.postgres_url and store.has_pending_work()):
        return None
    scheduler = SubagentScheduler(
        settings, store, registry, runtime, journal, authorization, lambda key: gateway.find_submission(key) is not None
    )
    workers.callback(scheduler.shutdown)
    return scheduler


PLUGIN = Plugin(
    host_services=(registry, MemberHistory, runtime, scheduler),
    session_records=(Reserved, Reported),
    session_projections=(CATALOG, TIMELINE),
)
