"""Dishka providers for one deployment and for individual delegated activations."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from functools import partial
from importlib.metadata import entry_points
from typing import NewType
from urllib.parse import urlparse

from dishka import Container, Provider, Scope, ValidationSettings, collect, from_context, make_container, provide

from personal_agent.agents import AgentGateway
from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation import ConversationService, LoopBudgetPolicy
from personal_agent.application.conversation.answer_results import DirectAnswerResult
from personal_agent.application.conversation.budget import ConversationBudget
from personal_agent.application.conversation.child_budget import ChildWorkBudget
from personal_agent.application.conversation.deferred_authorization import DeferredWorkAuthorization
from personal_agent.application.conversation.deferred_runtime import DeferredConversation
from personal_agent.application.conversation.history_compaction import bind_history_context
from personal_agent.application.conversation.journal import InMemoryInteractionJournal
from personal_agent.application.conversation.mcp_loading import MCPToolLoading
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.ports import (
    ConversationRevisionStore,
    InteractionArtifactPort,
    InteractionToolPort,
)
from personal_agent.application.conversation.session_goal import SessionGoalService
from personal_agent.application.conversation.skill_tool import SkillToolContribution
from personal_agent.application.conversation.skills import SkillCatalog
from personal_agent.application.conversation.workspace_changes import WorkspaceChangeService
from personal_agent.application.delegation import ChildActivation
from personal_agent.capabilities.contracts.model import StructuredModelClient
from personal_agent.capabilities.events import CapabilityEvents
from personal_agent.governance import ToolExecutor
from personal_agent.governance.policy import PolicyEngine, PolicyRules
from personal_agent.infra.session_model_catalog import DeployedSessionModelCatalog, build_session_model_catalog
from personal_agent.infra.storage.model_invocation_originals import FileModelInvocationOriginals
from personal_agent.infra.storage.postgres_agent_run_store import PostgresAgentRunStore
from personal_agent.infra.storage.postgres_tool_governance_store import PostgresToolGovernanceStore
from personal_agent.infra.storage.sqlite_conversation_journal import SqliteInteractionJournal
from personal_agent.infra.structured_model import build_structured_model_client
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.policy import PolicyEvaluator
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.kernel.contracts.tool_runtime import ToolAuditSink
from personal_agent.kernel.observability import PolicyDecisionRecorder
from personal_agent.kernel.prompt_registry import PromptCatalog

from .bash_execution import InstalledBash, bash_backend, bash_service, bash_tools
from .content_tools import (
    artifact_tools,
    file_tools,
    knowledge_tools,
    web_read_tools,
    web_search_tools,
    workspace_files,
)
from .conversation_controls import conversation_controls
from .conversation_tools import PluginContribution, SessionContributions
from .deferred_tool_access import DeferredToolAccess
from .deferred_workspace import DeferredWorkspace
from .delegation import BuildChild, Delegation, delegation, delegation_tools
from .experiment import Experiment, experiment, experiment_tools
from .goal_host import InstalledGoal, goal_tools
from .mcp_bindings import MCPToolSource, bind_mcp_tools
from .skills import skill_service, skill_tools
from .workspace_changes import workspace_changes, workspace_tools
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
    skills: SkillCatalog | None
    entry_allowed: Callable[[AuthenticatedPrincipal, str], bool]


class CoreProvider(Provider):
    scope = Scope.APP
    settings = from_context(Settings)
    prompts = from_context(PromptCatalog)
    deployment = from_context(Deployment)
    workers = from_context(ExitStack)
    contributions = collect(PluginContribution)

    @provide
    def catalog(self, deployment: Deployment) -> SkillCatalog | None:
        return deployment.skills

    @provide
    def sources(self, settings: Settings) -> Iterator[tuple[MCPToolSource, ...]]:
        with ExitStack() as resources:
            yield bind_mcp_tools(settings.mcp, resources)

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
    def model(self, settings: Settings, prompts: PromptCatalog) -> StructuredModelClient | None:
        return build_structured_model_client(settings.structured, settings.langsmith, prompts=prompts)

    @provide
    def journal(self, settings: Settings) -> SqliteInteractionJournal:
        return SqliteInteractionJournal(settings.data_dir / "conversation_journal")

    @provide
    def originals(self, settings: Settings) -> FileModelInvocationOriginals:
        return FileModelInvocationOriginals(settings.data_dir / "conversation_journal")

    @provide
    def sandbox(self, settings: Settings, journal: SqliteInteractionJournal) -> WorkspaceSandbox:
        sandbox = WorkspaceSandbox(settings.data_dir, settings.workspace_sandbox_config_path, journal)
        if settings.deferred_work.workspace_dir is not None and sandbox.approval_binding is not None:
            raise ValueError("共享子任务写入与独立工作区确认不能指向同一运行配置")
        return sandbox

    @provide
    def loop(self, settings: Settings) -> LoopBudgetPolicy:
        return LoopBudgetPolicy(**settings.interaction_loop.model_dump())

    @provide
    def budget(self, policy: LoopBudgetPolicy, journal: SqliteInteractionJournal,
               sandbox: WorkspaceSandbox) -> ConversationBudget:
        return ConversationBudget(policy, journal, sandbox.bash_authorization)

    @provide
    def deferred(self, journal: SqliteInteractionJournal, settings: Settings,
                 budget: ConversationBudget) -> DeferredConversation:
        return DeferredConversation(journal, settings.deferred_work, budget)

    @provide
    def authorization(self, journal: SqliteInteractionJournal, deployment: Deployment) -> DeferredWorkAuthorization:
        return DeferredWorkAuthorization(journal, entry_allowed=deployment.entry_allowed)

    @provide
    def workspace(self, settings: Settings, journal: SqliteInteractionJournal) -> DeferredWorkspace:
        return DeferredWorkspace(settings.deferred_work, journal)

    @provide
    def access(self, settings: Settings, workspace: DeferredWorkspace, deferred: DeferredConversation,
               container: Container) -> DeferredToolAccess:
        # Dispatch is possible only after the completed catalog has been published.
        return DeferredToolAccess(settings.deferred_work, workspace, deferred.parent_trace,
            lambda source, name, args: container.get(SessionContributions).allows_child(source, name, args),
            root_profile=settings.conversation_tools)

    @provide
    def events(self) -> CapabilityEvents:
        return CapabilityEvents()

    @provide
    def executor(self, events: CapabilityEvents, prompts: PromptCatalog, audit: ToolAuditSink,
                 policy: PolicyEngine, recorder: PolicyDecisionRecorder,
                 access: DeferredToolAccess, workers: ExitStack) -> ToolExecutor:
        executor = ToolExecutor(capability_events=events, prompts=prompts, audit_sink=audit,
            policy_engine=policy, policy_decisions=recorder, authorize_dispatch=access.authorize)
        workers.callback(executor.close)
        return executor

    @provide
    def gateway(self, settings: Settings, policy: PolicyEngine) -> AgentGateway:
        return AgentGateway(policy_engine=policy, store=PostgresAgentRunStore(settings.postgres_url))

    @provide
    def goal(self, settings: Settings, deployment: Deployment, journal: SqliteInteractionJournal,
             prompts: PromptCatalog) -> InstalledGoal:
        if deployment.host_web_sessions and settings.web.session_goal == "enabled":
            return InstalledGoal(SessionGoalService(journal.session_goal_store(), prompts=prompts))
        return InstalledGoal(None)

    @provide
    def answer(self, settings: Settings) -> DirectAnswerResult:
        return DirectAnswerResult(settings.answer_result)

    @provide
    def bindings(self, contributions: list[PluginContribution], executor: ToolExecutor,
                 journal: SqliteInteractionJournal, prompts: PromptCatalog) -> SessionContributions:
        return SessionContributions.assemble(contributions, executor, journal, prompts, MCPToolLoading(prompts))


def capacity_valid(settings: Settings) -> bool:
    return all(model.capacity is not None and model.capacity.provider_host == urlparse(model.base_url or "").hostname
               and model.capacity.model == model.model for model in (settings.openai, settings.structured))


@dataclass(frozen=True, slots=True)
class ChildRequest:
    activation: ChildActivation
    checkpoint: Callable[[InteractionTrace | None], None]
    budget: ChildWorkBudget


ChildConversation = NewType("ChildConversation", ConversationService)


class ConversationProvider(Provider):
    scope = Scope.APP

    @provide
    def catalog(self, settings: Settings, prompts: PromptCatalog) -> DeployedSessionModelCatalog:
        return build_session_model_catalog(settings, prompts=prompts)

    @provide
    def parent(self, settings: Settings, deployment: Deployment, prompts: PromptCatalog,
               model: StructuredModelClient | None, catalog: DeployedSessionModelCatalog,
               events: CapabilityEvents, access: DeferredToolAccess, sandbox: WorkspaceSandbox,
               bindings: SessionContributions, executor: ToolExecutor, decisions: PolicyDecisionRecorder,
               artifacts: ArtifactService, journal: SqliteInteractionJournal, originals: FileModelInvocationOriginals,
               answer: DirectAnswerResult, budget: ConversationBudget, deferred: DeferredConversation,
               changes: WorkspaceChangeService | None, skills: SkillToolContribution | None, goal: InstalledGoal,
               bash: InstalledBash, delegation: Delegation, experiment: Experiment,
               plugins: list[PluginContribution]) -> Iterator[ConversationService]:
        service = ConversationService(
            model, capability_events=events,
            interaction_channel_available=lambda principal, platform: platform == "web" and deployment.entry_allowed(principal, platform),
            session_model_catalog=catalog,
            session_tools_factory=bindings.for_session(
                settings.conversation_tools, access.parent_access(executor.get_definition, goal.allows_parent),
                child=False,
            ),
            deferred=deferred if delegation.agents is not None or bash.background is not None else None,
            prompts=prompts, policy_decisions=decisions, artifact_port=artifacts, workspace_changes=changes,
            budget=budget, journal=journal, model_originals=originals,
            experiment_deployment=experiment.deployment, experiment_completion=experiment.completion,
            bash_authorization=sandbox.bash_authorization, answer_result=answer, skill_tools=skills,
            session_goals=goal.service,
            context_hooks_factory=partial(
                bind_history_context, journal=journal, artifacts=artifacts, prompts=prompts,
            ) if model is not None else None,
            experiment_model_capacity_valid=capacity_valid(settings),
            action_diagnostics_reveal_field_names=settings.action_diagnostics_reveal_field_names,
        )
        with ExitStack() as resources:
            for plugin in plugins:
                for extension in plugin.extensions:
                    resources.enter_context(service.agent_events.bind(extension))
            yield service

    request = from_context(ChildRequest, scope=Scope.REQUEST)

    @provide(scope=Scope.APP)
    def child_factory(self, container: Container) -> BuildChild:
        @contextmanager
        def open_child(activation, checkpoint, budget):
            with container(context={ChildRequest: ChildRequest(activation, checkpoint, budget)}) as child:
                yield child.get(ChildConversation)
        return open_child

    @provide(scope=Scope.REQUEST)
    def conversation(self, request: ChildRequest, settings: Settings, prompts: PromptCatalog,
                     model: StructuredModelClient | None, access: DeferredToolAccess, sandbox: WorkspaceSandbox,
                     bindings: SessionContributions, executor: ToolExecutor, decisions: PolicyDecisionRecorder,
                     artifacts: ArtifactService, journal: SqliteInteractionJournal,
                     originals: FileModelInvocationOriginals, answer: DirectAnswerResult) -> ChildConversation:
        activation = request.activation
        bash = sandbox.bash_authorization if access.uses_unscoped_tools else None
        return ChildConversation(ConversationService(
            model, prompts=prompts, policy_decisions=decisions, artifact_port=artifacts,
            session_tools_factory=bindings.for_session(
                access.child_profile(activation),
                access.child_access(activation, request.checkpoint, executor.get_definition), child=True,
            ),
            journal=journal, model_originals=originals, budget=ConversationBudget(request.budget.policy, journal, bash),
            bash_authorization=bash, experiment_model_capacity_valid=capacity_valid(settings),
            answer_result=answer, runtime_checkpoint=request.checkpoint,
        ))


def mcp_tools(sources: tuple[MCPToolSource, ...]) -> PluginContribution:
    return PluginContribution(sources=sources)


def _extensions(names: tuple[str, ...]) -> Iterator[Callable[..., PluginContribution | Iterator[PluginContribution]]]:
    if not names:
        return
    available = entry_points(group="personal_agent.plugins")
    for name in names:
        matches = tuple(available.select(name=name))
        if len(matches) != 1:
            raise ValueError(f"插件 {name} 必须匹配唯一的 personal_agent.plugins 入口")
        factory = matches[0].load()
        if not callable(factory):
            raise TypeError(f"插件 {name} 必须提供可调用的工厂")
        yield factory


def build_container(settings: Settings, prompts: PromptCatalog, deployment: Deployment,
                    workers: ExitStack) -> Container:
    builtins = Provider(scope=Scope.APP)
    for source, port in (
        (SqliteInteractionJournal, ConversationRevisionStore), (SqliteInteractionJournal, InMemoryInteractionJournal),
        (ToolExecutor, InteractionToolPort), (ArtifactService, InteractionArtifactPort),
        (PolicyEngine, PolicyEvaluator), (PostgresToolGovernanceStore, ToolAuditSink),
    ):
        builtins.alias(source, provides=port)

    # Declaration order is observable in model tool schemas. Dependency resolution order is independent.
    enabled = settings.plugins.enabled
    if "web" in enabled:
        builtins.provide(web_read_tools)
    builtins.provide(artifact_tools)
    if "web" in enabled:
        builtins.provide(web_search_tools)
    if "knowledge" in enabled:
        builtins.provide(knowledge_tools)
    for factory in (goal_tools, experiment, experiment_tools, bash_backend, bash_service, bash_tools,
                    skill_service, skill_tools, workspace_changes, workspace_tools, workspace_files,
                    file_tools, conversation_controls, delegation, delegation_tools, mcp_tools):
        builtins.provide(factory)
    # Entry points can contribute capabilities, never replace the host's DI bindings.
    for factory in _extensions(settings.plugins.extensions):
        builtins.provide(factory, provides=PluginContribution)
    return make_container(
        CoreProvider(), builtins, ConversationProvider(),
        context={Settings: settings, PromptCatalog: prompts, Deployment: deployment, ExitStack: workers},
        validation_settings=ValidationSettings(implicit_override=True, nothing_overridden=True),
    )
