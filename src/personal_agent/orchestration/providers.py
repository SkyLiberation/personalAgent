"""Connect deployment services and isolated preset components."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass

from dishka import (
    Container,
    Provider,
    Scope,
    ValidationSettings,
    alias,
    collect,
    from_context,
    make_container,
    provide,
)

from personal_agent.agents import AgentGateway, ExternalAgent
from personal_agent.infra.storage.postgres_continuable_agent_store import PostgresContinuableAgentStore
from personal_agent.plugins.subagent.subagent.contracts import ActivationStore
from personal_agent.plugins.subagent.subagent.provider import SubagentProvider
from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.answer_results import DirectAnswerResult
from personal_agent.application.conversation.artifact_read_tool import (
    ArtifactReadContribution,
)
from personal_agent.application.conversation.deferred_authorization import (
    DeferredWorkAuthorization,
)
from personal_agent.application.conversation.deferred_runtime import (
    DeferredConversation,
)
from personal_agent.application.conversation.ports import InteractionArtifactPort
from personal_agent.application.conversation.resource_policy import ResourcePolicy
from personal_agent.application.conversation.session_goal import (
    SessionGoalService,
    SessionGoalStore,
)
from personal_agent.application.conversation.skills import WebAccount
from personal_agent.application.workspace.sandbox import SandboxSelectionStore
from personal_agent.capabilities.events import CapabilityEvents
from personal_agent.governance.policy import PolicyEngine, PolicyRules
from personal_agent.governance.tool_policies import ToolPolicy
from personal_agent.infra.storage.postgres_agent_run_store import PostgresAgentRunStore
from personal_agent.infra.storage.postgres_tool_governance_store import (
    PostgresToolGovernanceStore,
)
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.policy import PolicyEvaluator
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.contracts.tool_runtime import ToolAuditSink
from personal_agent.kernel.observability import PolicyDecisionRecorder
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.plugins.core.agent_loop.plugin import LoopPreset
from personal_agent.plugins.core.session_data.deferred_journal import (
    DeferredConversationJournal,
)
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData
from personal_agent.plugins.core.tools.plugin import ToolAuthorization, ToolHost, Tools
from personal_agent.plugins.execution.bash import bash_backend, bash_service
from personal_agent.plugins.execution.experiment import experiment
from personal_agent.plugins.mcp.client.plugin import open_sources
from personal_agent.plugins.llm.llm.plugin import MODEL_EXTENSIONS
from personal_agent.plugins.workspace.content import workspace_files

from .agent_roles import AgentRoles
from .deferred_tool_access import DeferredToolAccess
from .deferred_workspace import DeferredWorkspace
from .goal_host import InstalledGoal
from .plugin_api import InstalledContribution, SessionContributions
from .plugin_loader import HOST_SESSION_INTERNALS, install_host, install_preset
from .session_host import SessionHost
from .session_views import WebSessionViews
from .workspace_sandbox import WorkspaceSandbox


def _policy_rules_from_settings(settings: Settings) -> PolicyRules:
    """Build the policy override rule set from configured allow/deny lists."""
    cfg = settings.policy
    return PolicyRules(
        deny_users=frozenset(cfg.deny_users),
        allow_users=frozenset(cfg.allow_users),
        deny_sources=frozenset(cfg.deny_sources),
        allow_sources=frozenset(cfg.allow_sources),
        deny_tools=frozenset(cfg.deny_tools),
        deny_scopes=frozenset(cfg.deny_scopes),
        require_confirmation_for_high_risk=cfg.require_confirmation_for_high_risk,
    )


@dataclass(frozen=True, slots=True)
class Deployment:
    host_web_sessions: bool
    web_account: WebAccount | None
    sessions: SessionHost


class CoreProvider(Provider):
    scope = Scope.APP
    settings = from_context(Settings)
    prompts = from_context(PromptCatalog)
    deployment = from_context(Deployment)
    workers = from_context(ExitStack)
    roles = from_context(AgentRoles)
    external_agents = collect(ExternalAgent)
    subagent_providers = collect(SubagentProvider)

    @provide
    def child_store(self, settings: Settings) -> ActivationStore:
        return PostgresContinuableAgentStore(settings.postgres_url)

    tool_policies = collect(ToolPolicy)
    web_views = provide(WebSessionViews)

    @provide
    def account(self, deployment: Deployment) -> WebAccount | None:
        return deployment.web_account

    @provide
    def policy(self, settings: Settings, prompts: PromptCatalog) -> PolicyEngine:
        return PolicyEngine(_policy_rules_from_settings(settings), prompts=prompts)

    @provide
    def audit(self, settings: Settings) -> PostgresToolGovernanceStore:
        return PostgresToolGovernanceStore(settings.postgres_url)

    @provide
    def recorder(self, audit: PostgresToolGovernanceStore) -> PolicyDecisionRecorder:
        return PolicyDecisionRecorder(audit.record_policy_decision)

    @provide
    def artifacts(self, settings: Settings, prompts: PromptCatalog) -> ArtifactService:
        return ArtifactService(settings, prompts=prompts)

    @provide
    def sandbox(self, settings: Settings, journal: ReadonlySessionData, selections: SandboxSelectionStore) -> WorkspaceSandbox:
        sandbox = WorkspaceSandbox(settings.data_dir, settings.workspace_sandbox_config_path, journal, selections)
        if settings.deferred_work.workspace_dir is not None and sandbox.approval_binding is not None:
            raise ValueError("共享子任务写入与独立工作区确认不能指向同一运行配置")
        return sandbox

    @provide
    def deferred(self, journal: DeferredConversationJournal, settings: Settings,
                 roles: AgentRoles, container: Container) -> DeferredConversation:
        def resolve(binding: AgentPreset) -> ResourcePolicy:
            root = roles.root(recorded=binding)
            return container.get(ResourcePolicy, component=root.id)

        return DeferredConversation(journal, settings.deferred_work, resolve)

    @provide
    def authorization(self, journal: DeferredConversationJournal, deployment: Deployment) -> DeferredWorkAuthorization:
        return DeferredWorkAuthorization(journal, entry_allowed=deployment.sessions.entry_allowed)

    @provide
    def workspace(self, settings: Settings, journal: DeferredConversationJournal) -> DeferredWorkspace:
        return DeferredWorkspace(settings.deferred_work, journal)

    @provide
    def access(self, settings: Settings, workspace: DeferredWorkspace, deferred: DeferredConversation,
               container: Container) -> DeferredToolAccess:
        # Dispatch is possible only after the completed catalog has been published.
        return DeferredToolAccess(settings.deferred_work, workspace, deferred.parent_trace,
            lambda name: container.get(ToolHost).presets[name])

    @provide
    def events(self) -> CapabilityEvents:
        return CapabilityEvents()

    @provide
    def gateway(self, settings: Settings, policy: PolicyEngine, providers: list[ExternalAgent]) -> AgentGateway:
        return AgentGateway(policy_engine=policy, store=PostgresAgentRunStore(settings.postgres_url),
                            providers=providers)

    @provide
    def goal(self, settings: Settings, deployment: Deployment, open_store: Callable[[], SessionGoalStore],
             prompts: PromptCatalog) -> InstalledGoal:
        if "tool-goal" in settings.root_plugins and deployment.host_web_sessions and settings.web.session_goal == "enabled":
            return InstalledGoal(SessionGoalService(open_store(), prompts=prompts))
        return InstalledGoal(None)

    @provide
    def answer(self, settings: Settings, prompts: PromptCatalog) -> DirectAnswerResult:
        return DirectAnswerResult(settings.answer_result, prompts=prompts)

    @provide
    def session_host(self, deployment: Deployment) -> SessionHost:
        return deployment.sessions


class ConversationProvider(Provider):
    scope = Scope.APP

    loop_preset = provide(LoopPreset)
    authorization = alias(DeferredToolAccess, provides=ToolAuthorization)
    contributions = collect(InstalledContribution)
    bindings = provide(SessionContributions.combine)
    artifact_reads = provide(ArtifactReadContribution)


def build_container(settings: Settings, prompts: PromptCatalog, deployment: Deployment,
                    workers: ExitStack) -> Container:
    builtins = Provider(scope=Scope.APP)
    for source, port in (
        (ArtifactService, InteractionArtifactPort),
        (PolicyEngine, PolicyEvaluator), (PostgresToolGovernanceStore, ToolAuditSink),
    ):
        builtins.alias(source, provides=port)

    # Bash also needs the experiment deployment when no experiment tool is selected.
    for factory in (experiment, bash_backend, bash_service, workspace_files, open_sources):
        builtins.provide(factory)
    packages = install_host(builtins, settings)
    roles = AgentRoles.compile(settings)
    host = (CoreProvider(), builtins)
    # Only the host may see the collection. Presets cannot resolve a sibling's services.
    drivers = Provider(scope=Scope.APP)
    drivers.collect(LoopPreset)
    drivers.collect(Tools)
    components = []
    for preset in settings.profile.compositions:
        provider = ConversationProvider(component=preset.id)
        # Only import host exports. Sibling components never export into one another.
        for shared in host:
            for source in (*shared.factories, *shared.aliases, *shared.context_vars):
                # Deployment extensions are private to the service that assembles them.
                if source.provides.type_hint not in (ExternalAgent, SubagentProvider, ActivationStore, *MODEL_EXTENSIONS, *HOST_SESSION_INTERNALS, ToolPolicy, ToolHost):
                    provider.alias(source.provides.type_hint, component="")
        binding = roles.roots.get(preset.id) or roles.children[preset.id]
        install_preset(provider, preset, binding, packages, settings.profile.tool_plugins)
        drivers.alias(LoopPreset, component=preset.id)
        drivers.alias(Tools, component=preset.id)
        components.append(provider)
    return make_container(
        *host, *components, drivers,
        context={AgentRoles: roles, Settings: settings, PromptCatalog: prompts, Deployment: deployment, ExitStack: workers},
        validation_settings=ValidationSettings(implicit_override=True, nothing_overridden=True),
    )
