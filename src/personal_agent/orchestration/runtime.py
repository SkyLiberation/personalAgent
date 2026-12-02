from __future__ import annotations

from personal_agent.infra.artifact_ripgrep import RipgrepArtifactSearch

from datetime import UTC, datetime
from functools import partial
import logging
from typing import TYPE_CHECKING

from urllib.parse import urlparse

from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.policy import EntryPolicyDenied, EntrySource, PolicyDecision, PolicyDecisionEvent, PolicyInput
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, SessionId
from personal_agent.kernel.contracts.agent import AgentGovernance, SubagentProfile
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.langsmith_tracing import configure_langsmith_environment
from personal_agent.kernel.observability import PolicyDecisionRecorder
from personal_agent.infra.structured_model import build_structured_model_client
from personal_agent.kernel.prompts import create_prompt_catalog
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.governance.policy import PolicyEngine, PolicyRules
from personal_agent.infra.storage.postgres_tool_governance_store import (
    PostgresToolGovernanceStore,
)
from personal_agent.infra.storage.postgres_procedure_definition_store import (
    PostgresProcedureDefinitionStore,
)
from personal_agent.infra.storage.postgres_agent_trace_store import (
    PostgresAgentTraceStore,
)
from personal_agent.infra.storage.postgres_execution_replay_store import (
    PostgresExecutionReplayStore,
)
from personal_agent.infra.storage.postgres_agent_run_store import PostgresAgentRunStore
from personal_agent.governance import ToolExecutor
from personal_agent.orchestration.mcp_bindings import MCPToolSource
from personal_agent.orchestration.workspace_changes import bind_workspace_changes
from personal_agent.tools import (
    build_enterprise_knowledge_search_tool,
    build_write_artifact_tool,
    build_retrieval_experiment_tool,
    build_raw_wiki_search_tools,
    build_web_search_tool,
    build_web_read_tool,
)
from personal_agent.agents import AgentGateway, GPTResearcherA2AAdapter
from personal_agent.infra.storage.model_invocation_originals import FileModelInvocationOriginals
from personal_agent.infra.storage.sqlite_conversation_journal import SqliteInteractionJournal
from personal_agent.planning.step_projection_validator import StepProjectionValidator
from personal_agent.runtime.procedure_runtime import PROCEDURE_CATALOG
from personal_agent.capabilities.inventory import (
    A2AAssemblyDefinition,
)
from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.capture import CaptureService
from personal_agent.application.conversation import (
    ConversationEventListener,
    ConversationService,
    LoopBudgetPolicy,
)
from personal_agent.application.conversation.budget import ConversationBudget
from personal_agent.application.conversation.deferred_controls import deferred_control_definitions
from personal_agent.application.conversation.deferred_runtime import DeferredConversation
from personal_agent.application.conversation.deferred_results import parent_task
from personal_agent.application.conversation.local_tools import conversation_tool_definitions
from personal_agent.application.conversation.model_history import LoopFeedbackProvider
from personal_agent.application.conversation.model_invocations import read_model_request, read_model_response
from personal_agent.application.conversation.service import submitted_turn_id
from personal_agent.application.conversation.errors import ConversationInputError, ConversationOperationNotFound
from personal_agent.application.conversation.models import ConversationHistoryTurn, ConversationSessionSummary
from personal_agent.application.conversation.runtime_metrics import (
    SessionMetricsView, TurnMetricsView, project_session_metrics, project_turn_metrics, read_metrics_snapshot,
)
from personal_agent.orchestration.capability_inventory import (
    build_runtime_capability_inventory,
)
from personal_agent.orchestration.deferred_host import DeferredHost
from personal_agent.orchestration.goal_host import GoalRoundHost
from personal_agent.application.conversation.session_goal import SessionGoalService, SessionGoalView, is_goal_command
from personal_agent.application.conversation.session_goal_tools import SESSION_GOAL_TOOLS

if TYPE_CHECKING:
    from personal_agent.application.conversation.skills import SkillCatalog

logger = logging.getLogger(__name__)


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


class AgentRuntime:
    """Composition root for conversation and domain application services."""

    def __init__(
        self,
        settings: Settings,
        *, prompts: PromptCatalog | None = None,
        mcp_sources: tuple[MCPToolSource, ...] = (),
        session_event_listeners: tuple[ConversationEventListener, ...] = (),
        skill_catalog: "SkillCatalog | None" = None,
        host_web_goals: bool = False,
    ) -> None:
        if not settings.postgres_url:
            raise ValueError(
                "PERSONAL_AGENT_POSTGRES_URL is required for business persistence."
            )
        self.settings = settings
        self._prompts = prompts if prompts is not None else create_prompt_catalog(settings.prompt_language)
        configure_langsmith_environment(settings.langsmith)
        self._policy_engine = PolicyEngine(_policy_rules_from_settings(settings), prompts=self._prompts)
        self.tool_governance_store = PostgresToolGovernanceStore(settings.postgres_url)
        self.procedure_definition_store = PostgresProcedureDefinitionStore(
            settings.postgres_url
        )
        self.agent_trace_store = PostgresAgentTraceStore(settings.postgres_url)
        self.execution_replay_store = PostgresExecutionReplayStore(
            settings.postgres_url
        )
        self._policy_decisions = PolicyDecisionRecorder(
            self.tool_governance_store.record_policy_decision
        )
        self.artifact_service = ArtifactService(settings, prompts=self._prompts)
        self._structured_client = build_structured_model_client(
            settings.structured,
            settings.langsmith,
            prompts=self._prompts,
        )
        conversation_root = self.settings.data_dir / "conversation_journal"
        conversation_journal = SqliteInteractionJournal(conversation_root)
        self._session_goals = (
            SessionGoalService(conversation_journal.session_goal_store(), prompts=self._prompts) if host_web_goals else None
        )
        self._goal_host = GoalRoundHost(self._session_goals, self._advance_goal) if self._session_goals else None
        loop_policy = LoopBudgetPolicy(**self.settings.interaction_loop.model_dump())
        deferred = DeferredConversation(conversation_journal, settings.deferred_work, loop_policy)

        def parent_closed(binding: ParentTaskBinding) -> bool:
            trace = conversation_journal.get(binding.turn_id)
            return (trace is None or not conversation_journal.parent_open(binding)
                    or not self._entry_policy_decision(binding.principal, trace.source_platform).allowed)

        from personal_agent.orchestration.deferred_workspace import DeferredWorkspace

        workspace_grants = DeferredWorkspace(settings.deferred_work, conversation_journal, deferred.read_only)
        if settings.deferred_work.workspace_dir is not None and settings.workspace_changes is not None:
            raise ValueError("共享子任务写入与独立工作区确认不能指向同一运行配置")
        self._tool_executor = ToolExecutor(
            prompts=self._prompts,
            audit_sink=self.tool_governance_store,
            policy_engine=self._policy_engine,
            policy_decisions=self._policy_decisions,
            authorize_dispatch=workspace_grants.authorize,
        )
        self.agent_run_store = PostgresAgentRunStore(settings.postgres_url)
        self._agent_gateway = AgentGateway(
            policy_engine=self._policy_engine,
            store=self.agent_run_store,
        )
        if self.settings.gpt_researcher_a2a.enabled:
            self._agent_gateway.register(
                GPTResearcherA2AAdapter(
                    self.settings.gpt_researcher_a2a,
                    self.artifact_service,
                )
            )
        self._register_tools()
        experiment_deployment = None
        experiment_completion = None
        bash_profile = None
        bash_authorization = None
        bash_execution = None
        bash_service = None
        bash_jobs = None
        if (self.settings.retrieval_experiment_config_path is not None
                and self.settings.bash_execution_config_path is not None):
            raise ValueError("Python通用分析许可与检索部署不能同时配置")
        if self.settings.retrieval_experiment_config_path is not None:
            from personal_agent.infra.retrieval_experiment.deployment import load_retrieval_deployment
            from personal_agent.infra.retrieval_experiment.backend import DockerExperimentBackend
            from personal_agent.application.conversation.execution_records import ExperimentExecutionRecords
            from personal_agent.application.retrieval_experiment.service import RetrievalExperimentService
            experiment_deployment, experiment_environment = load_retrieval_deployment(
                self.settings.retrieval_experiment_config_path)
            experiment_service = RetrievalExperimentService(
                artifacts=self.artifact_service, journal=ExperimentExecutionRecords(conversation_journal),
                execution=DockerExperimentBackend(deployment=experiment_deployment, environment=experiment_environment, prompts=self._prompts),
                deployment=experiment_deployment, prompts=self._prompts,
            )
            self._tool_executor.register(build_retrieval_experiment_tool(experiment_service, prompts=self._prompts))
            from personal_agent.application.bash_execution.models import (
                BashExecutionLimits, BashExecutionProfile,
            )
            candidate_limits = experiment_deployment.limits
            bash_profile = BashExecutionProfile(
                authorized_principal=experiment_deployment.authorized_principal,
                deployment_digest=experiment_deployment.deployment_digest,
                limits=BashExecutionLimits(
                    timeout_seconds=candidate_limits.candidate_timeout_seconds,
                    stdout_bytes=candidate_limits.stdout_bytes,
                    stderr_bytes=candidate_limits.stderr_bytes,
                ),
            )
            from personal_agent.application.retrieval_experiment.delivery import RetrievalExperimentCompletionService
            from personal_agent.application.conversation.research_delivery import ResearchExperimentCompletionUseCase
            experiment_completion = ResearchExperimentCompletionUseCase(
                experiments=RetrievalExperimentCompletionService(
                    experiments=experiment_service, prompts=self._prompts,
                ), artifacts=self.artifact_service, prompts=self._prompts,
            )
        if self.settings.bash_execution_config_path is not None:
            from personal_agent.infra.bash_execution.deployment import load_bash_deployment

            bash_config = load_bash_deployment(self.settings.bash_execution_config_path)
            bash_authorization = bash_config.authorization
            workspace = bash_authorization.workspace
            if workspace is not None and (
                not self.settings.mcp.enabled or not any(
                    server.enabled and server.server_id == workspace.mcp_server_id
                    for server in self.settings.mcp.servers
                )
            ):
                raise ValueError("The MCP server bound to the Bash workspace is not enabled")
            bash_profile = bash_authorization.execution_profile()
        if bash_profile is not None:
            from personal_agent.application.bash_execution.service import BashExecutionService
            from personal_agent.application.conversation.execution_records import BashExecutionRecords
            from personal_agent.infra.bash_execution.backend import NativeBashExecutionBackend
            from personal_agent.tools.bash import build_bash_job_tools, build_bash_tool
            from personal_agent.infra.bash_execution.jobs import SqliteBashBackgroundJobs

            if bash_profile.allow_background:
                bash_jobs = SqliteBashBackgroundJobs(self.settings.data_dir / "bash_jobs.sqlite3")

            bash_execution = NativeBashExecutionBackend(
                work_root=self.settings.data_dir / "bash_execution_jobs",
                profile=bash_profile, prompts=self._prompts,
            )
            bash_service = BashExecutionService(
                artifacts=self.artifact_service, journal=BashExecutionRecords(conversation_journal, jobs=bash_jobs), execution=bash_execution,
                profile=bash_profile, prompts=self._prompts,
                jobs=bash_jobs, parent_for=deferred.parent_for, enqueue=conversation_journal.enqueue,
                reserve=deferred.reserve, settle=lambda parent, work: conversation_journal.settle_work(parent, work, tokens=0, steps=0),
                deadline_for=lambda parent: (conversation_journal.budget_limits(parent) or deferred.limits(parent)).deadline_at,
                is_parent_closed=parent_closed,
            )
            self._tool_executor.register(build_bash_tool(bash_service, prompts=self._prompts))
            if bash_service.background_enabled:
                for definition in build_bash_job_tools(bash_service, prompts=self._prompts):
                    self._tool_executor.register(definition)
        self._bash_backend = bash_execution
        skill_scripts = None
        if skill_catalog is None and settings.skill_root is not None:
            from personal_agent.infra.skill_files import load_skill_catalog

            skill_catalog = load_skill_catalog(settings.skill_root)
        if skill_catalog is not None:
            from personal_agent.infra.skill_files import read_skill_scripts
            from personal_agent.tools.load_skill import build_load_skill_tool

            if skill_catalog.available:
                self._tool_executor.register(build_load_skill_tool(skill_catalog, prompts=self._prompts))
                if bash_profile is not None:
                    from personal_agent.application.bash_execution.models import BASH_DEFAULT_INPUTS_DIR, BASH_SHARED_INPUTS_DIR
                    from personal_agent.application.conversation.skills import publish_skill_scripts

                    input_root = BASH_SHARED_INPUTS_DIR if bash_profile.workspace is not None else BASH_DEFAULT_INPUTS_DIR
                    skill_scripts = partial(publish_skill_scripts, input_root=input_root,
                                            read_scripts=read_skill_scripts, artifacts=self.artifact_service)
        from personal_agent.application.conversation.answer_results import DirectAnswerResult
        from personal_agent.application.conversation.durable_tools import ConversationDurableTools
        from personal_agent.application.conversation.history_compaction import bind_history_context
        from personal_agent.application.conversation.skill_tool import SkillToolContribution
        from personal_agent.orchestration.conversation_tools import bind_tool_step_handlers

        answer_result = DirectAnswerResult(self.settings.answer_result)
        workspace_changes, self._close_workspace_tools = bind_workspace_changes(
            settings, mcp_sources, policy=self._policy_engine, decisions=self._policy_decisions,
            audit=self.tool_governance_store, journal=conversation_journal, prompts=self._prompts,
        )
        artifact_search = RipgrepArtifactSearch(prompts=self._prompts)
        for definition in conversation_tool_definitions(
            artifact_port=self.artifact_service, artifact_search=artifact_search,
            prompts=self._prompts,
        ):
            self._tool_executor.register(definition)
        skill_tools = SkillToolContribution(
            skill_catalog, skill_scripts, journal=conversation_journal,
            profile=settings.conversation_tools, prompts=self._prompts,
        ) if skill_catalog is not None else None
        model_originals = FileModelInvocationOriginals(conversation_root)
        self._read_metrics_snapshot = partial(read_metrics_snapshot, load_model_request=partial(read_model_request, model_originals),
                                              load_model_response=partial(read_model_response, model_originals))
        self._session_runs = conversation_journal.session_runs
        self._continuable_agents = None
        local_profile = None
        if settings.deferred_work.local_agents or settings.gpt_researcher_a2a.enabled:
            from personal_agent.application.delegation import ContinuableAgents
            from personal_agent.infra.storage.postgres_continuable_agent_store import PostgresContinuableAgentStore
            from personal_agent.orchestration.local_child_agent import LocalChildAgent

            config = settings.deferred_work
            child_store = PostgresContinuableAgentStore(settings.postgres_url)
            child_policy = loop_policy.model_copy(update={"max_total_tokens": config.child_tokens,
                "max_model_turns": config.child_steps, "max_agent_calls": 0})

            def build_child(activation, checkpoint):
                def check_access(trace, name, arguments):
                    checkpoint(trace)
                    definition = self._tool_executor.get_definition(name)
                    return workspace_grants.allows_child(activation, definition, arguments) if definition else False

                return ConversationService(self._structured_client,
                    tool_handlers_factory=partial(bind_tool_step_handlers, tools=self._tool_executor,
                        journal=conversation_journal, skill=None, workspace=None, prompts=self._prompts,
                        profile=settings.conversation_tools),
                    durable_tools=ConversationDurableTools(journal=conversation_journal, artifact_port=self.artifact_service,
                        experiment_deployment=None, bash_authorization=None, prompts=self._prompts),
                    prompts=self._prompts, policy_decisions=self._policy_decisions,
                    tool_port=self._tool_executor, artifact_port=self.artifact_service,
                    journal=conversation_journal, model_originals=model_originals,
                    budget=ConversationBudget(child_policy, conversation_journal, None),
                    answer_result=answer_result,
                    tool_profile=settings.conversation_tools, tool_access=check_access,
                    runtime_checkpoint=checkpoint,
                )

            local_agent = LocalChildAgent(journal=conversation_journal, workspace=workspace_grants,
                artifacts=self.artifact_service, build_conversation=build_child, is_closed=child_store.is_closed,
                parent_closed=parent_closed)

            def reserve_child(activation):
                if not deferred.reserve(activation.parent, activation.activation_ref, tokens=config.child_tokens,
                        steps=config.child_steps, child_ref=activation.child_ref,
                        output_paths=workspace_grants.storage_keys(activation.output_paths)):
                    raise PermissionError("任务的共享额度或写入授权不足。")

            def settle_child(activation, result):
                local = activation.session.protocol == "local"
                conversation_journal.settle_work(activation.parent, activation.activation_ref,
                    tokens=result.tokens if local else config.child_tokens,
                    steps=result.steps if local else config.child_steps)

            local_description = "Run a bounded task in a separate child session and continue it with new evidence later."
            if config.workspace_writers or config.workspace_handles:
                local_description += (" For file creation, assign exact output paths and direct the child to the "
                    "governed workspace tools instead of shell execution. Available writer tool names: "
                    + ", ".join(sorted(set(config.workspace_writers) | set(config.workspace_handles))) + ".")
            local_profile = SubagentProfile(agent_id="local", provider="conversation", protocol="local",
                description=local_description,
                task_types=("delegation",), allowed_operations=("delegate", "read"), max_turns=config.child_steps,
                max_runtime_seconds=config.deadline_seconds,
                governance=AgentGovernance(risk_level="low", side_effects=(), data_egress_class="none", trust_level="local"),
            ) if config.local_agents else None
            self._continuable_agents = ContinuableAgents(gateway=self._agent_gateway, store=child_store,
                local_profile=local_profile, run_local=local_agent.execute, cancel_local=local_agent.cancel,
                enqueue=conversation_journal.enqueue, reserve=reserve_child, settle=settle_child,
                is_parent_closed=parent_closed, max_workers=config.max_active_agents)
        self._local_child_profile = local_profile

        self._deferred_host = None
        if self._continuable_agents is not None or (bash_service is not None and bash_service.background_enabled):
            def parent_for_tool(context):
                if not isinstance(context.origin, ModelToolOrigin):
                    raise PermissionError("Deferred work requires an original Conversation action")
                return deferred.parent_for(context.execution_scope)

            profiles = self._agent_gateway.profiles()
            if local_profile is not None:
                profiles = (local_profile, *profiles)
            for definition in deferred_control_definitions(parent_for=parent_for_tool,
                    known_work=conversation_journal.known_work, read_only_for=deferred.read_only, agents=self._continuable_agents,
                    profiles=profiles, output_paths_for=workspace_grants.normalize_paths,
                    requires_workspace_scope=settings.deferred_work.workspace_dir is not None,
                    deadline_for=lambda parent: (conversation_journal.budget_limits(parent) or deferred.limits(parent)).deadline_at):
                self._tool_executor.register(definition)

            def resume_parent(binding: ParentTaskBinding):
                trace = conversation_journal.get(binding.turn_id)
                if trace is None or parent_task(trace) != binding or trace.final_message is not None:
                    return None
                try:
                    self.authorize_entry(binding.principal, trace.source_platform, preflight=True)
                except EntryPolicyDenied:
                    conversation_journal.close_deferred(binding)
                    return None
                limits = conversation_journal.budget_limits(binding)
                if (limits is not None and datetime.now(UTC) >= limits.deadline_at
                        and conversation_journal.active_work(binding)):
                    return None
                view = self._conversation_service.respond(session_id=binding.session_id, principal=binding.principal,
                    turn_id=binding.turn_id, source_platform=trace.source_platform)
                if self._goal_host is not None and trace.source_platform == "web":
                    self._goal_host.wake(binding.principal, binding.session_id)
                return view

            self._deferred_host = DeferredHost(ready=conversation_journal.ready_deferred_turns,
                resume=resume_parent, agents=self._continuable_agents,
                bash=bash_service if bash_service is not None and bash_service.background_enabled else None)

        def parent_tool_access(trace, name, _arguments):
            if name in SESSION_GOAL_TOOLS:
                return self._session_goals is not None and trace.source_platform == "web"
            definition = self._tool_executor.get_definition(name)
            return definition is not None and workspace_grants.allows_parent(definition)

        self._conversation_service = ConversationService(
            self._structured_client,
            tool_handlers_factory=partial(bind_tool_step_handlers, tools=self._tool_executor,
                                          journal=conversation_journal, skill=skill_tools,
                                          workspace=workspace_changes, prompts=self._prompts,
                                          session_goals=self._session_goals,
                                          profile=settings.conversation_tools),
            durable_tools=ConversationDurableTools(
                journal=conversation_journal, artifact_port=self.artifact_service,
                experiment_deployment=experiment_deployment, bash_authorization=bash_authorization,
                prompts=self._prompts,
                bash_jobs=bash_jobs,
            ),
            deferred=deferred if self._deferred_host is not None else None,
            tool_access=parent_tool_access if settings.deferred_work.workspace_dir is not None else None,
            prompts=self._prompts,
            policy_decisions=self._policy_decisions,
            tool_port=self._tool_executor,
            artifact_port=self.artifact_service,
            workspace_changes=workspace_changes,
            budget=ConversationBudget(
                loop_policy,
                conversation_journal,
                bash_authorization,
            ),
            journal=conversation_journal,
            model_originals=model_originals,
            experiment_deployment=experiment_deployment,
            experiment_completion=experiment_completion,
            bash_authorization=bash_authorization,
            answer_result=answer_result,
            tool_profile=settings.conversation_tools,
            skill_tools=skill_tools,
            session_goals=self._session_goals,
            user_waiting=self._goal_host.user_waiting if self._goal_host is not None else None,
            context_hooks_factory=partial(
                bind_history_context, journal=conversation_journal, artifacts=self.artifact_service,
                prompts=self._prompts,
            ) if self.artifact_service is not None and self._structured_client is not None else None,
            session_event_listeners=session_event_listeners,
            experiment_model_capacity_valid=all(
                config.capacity is not None
                and config.capacity.provider_host == urlparse(config.base_url or "").hostname
                and config.capacity.model == config.model
                for config in (self.settings.openai, self.settings.structured)
            ),
            action_diagnostics_reveal_field_names=(
                self.settings.action_diagnostics_reveal_field_names
            ),
        )
        for source in mcp_sources:
            self._tool_executor.register_source(source)
        self._mcp_sources = mcp_sources
        self._sync_procedure_definitions()
        self._step_projection_validator = StepProjectionValidator(
            tool_executor=self._tool_executor
        )

    def close(self) -> None:
        if self._goal_host is not None:
            self._goal_host.close()
        if self._deferred_host is not None:
            self._deferred_host.close()
        self._tool_executor.close()
        if self._close_workspace_tools is not None:
            self._close_workspace_tools()
        if self._bash_backend is not None:
            self._bash_backend.close_task_workspace()

    def startup(self) -> None:
        if self._deferred_host is not None:
            self._deferred_host.start()

    @property
    def agent_gateway(self) -> AgentGateway:
        return self._agent_gateway

    def _sync_procedure_definitions(self) -> None:
        try:
            self.procedure_definition_store.sync_registry(PROCEDURE_CATALOG)
        except Exception:
            logger.exception("Failed to sync procedure definitions")

    # ---- tool registry ----

    def _register_tools(self) -> None:
        web_reader = CaptureService(self.settings, logger, prompts=self._prompts)
        self._tool_executor.register(build_web_read_tool(self.settings, web_reader, prompts=self._prompts))
        self._tool_executor.register(build_write_artifact_tool(self.artifact_service, prompts=self._prompts))
        if self.settings.web_search_available:
            from personal_agent.application.capture.providers.web_search import (
                build_web_search_provider,
            )

            web_provider = build_web_search_provider(self.settings)
            self._tool_executor.register(
                build_web_search_tool(self.settings, web_provider, prompts=self._prompts)
            )
        for raw_wiki_tool in build_raw_wiki_search_tools(
            self.settings.enterprise_knowledge
        ):
            self._tool_executor.register(raw_wiki_tool)
        self._tool_executor.register(
            build_enterprise_knowledge_search_tool(self._tool_executor)
        )

    def list_tools(self, *, include_internal: bool = False):
        if include_internal:
            return self._tool_executor.list_definitions()
        return tuple(
            tool for tool in self._tool_executor.list_definitions(exposures={"public_agent", "scoped_agent", "admin"})
            if not tool.conversation_only
        )

    def capability_inventory(self):
        snapshot = self._tool_executor.inventory_snapshot()
        agent_profiles = self._agent_gateway.profiles()
        if self._local_child_profile is not None:
            agent_profiles = (self._local_child_profile, *agent_profiles)
        return build_runtime_capability_inventory(
            tools=snapshot.adapters,
            definitions=snapshot.definitions,
            mcp_config=self.settings.mcp,
            mcp_sources=(source.status() for source in self._mcp_sources),
            agent_profiles=agent_profiles,
            a2a_assembly=(
                A2AAssemblyDefinition(
                    agent_id="gpt_researcher",
                    implementation_present=True,
                    configuration_state=(
                        "enabled"
                        if self.settings.gpt_researcher_a2a.enabled
                        else "disabled"
                    ),
                ),
            ),
        )

    def execute_tool(
        self, name: str, arguments: dict[str, object], *,
        execution_scope: ExecutionScope, source_platform: EntrySource, admin_tool_access: bool = False,
    ):
        self.authorize_entry(execution_scope.principal, source_platform)
        return self._tool_executor.invoke_direct(
            name,
            arguments,
            execution_scope=execution_scope,
            source_platform=source_platform,
            admin_tool_access=admin_tool_access,
        )

    # ---- tool audit query API (P1) ----

    def query_tool_audit(self, **filters):
        return self.tool_governance_store.query_audit_events(**filters)

    def query_policy_decisions(self, **filters):
        return self.tool_governance_store.query_policy_decisions(**filters)

    def trace_tool_call(self, idempotency_key: str, *, reveal: bool = False):
        return self.tool_governance_store.trace_idempotency(
            idempotency_key, reveal=reveal
        )

    def audit_metrics(self, *, window_hours: int = 24):
        return self.tool_governance_store.audit_metrics(window_hours=window_hours)

    # ---- public properties (delegate to private fields so test mocks are visible) ----

    @property
    def tool_executor(self):
        return self._tool_executor

    @property
    def step_projection_validator(self):
        return self._step_projection_validator

    def authorize_entry(
        self, principal: AuthenticatedPrincipal, source_platform: EntrySource, *, preflight: bool = False
    ) -> None:
        decision = self._entry_policy_decision(principal, source_platform)
        if not preflight or not decision.allowed:
            self._policy_decisions.record(PolicyDecisionEvent(
                action="entry_access", effect=decision.effect, rule=decision.rule,
                reason=decision.reason, user_id=principal.principal_id,
                source_platform=source_platform, permission_scope="agent:entry", execution_mode="entry",
            ))
        if not decision.allowed:
            raise EntryPolicyDenied(decision.reason)

    def _entry_policy_decision(self, principal: AuthenticatedPrincipal, source_platform: EntrySource) -> PolicyDecision:
        return self._policy_engine.evaluate(PolicyInput(
            action="entry_access", principal=principal, source_platform=source_platform,
            execution_mode="entry", permission_scope="agent:entry",
        ))

    def converse(self, *, principal: AuthenticatedPrincipal, source_platform: EntrySource, **kwargs):
        if kwargs.get("session_id", "").startswith("child_"):
            raise PermissionError("Child sessions are only accessible through their direct parent")
        self.authorize_entry(principal, source_platform)
        if source_platform != "web" or self._goal_host is None:
            message = kwargs.get("message")
            if message is not None and is_goal_command(message.content):
                raise ConversationInputError("请在 Web 对话中使用 /goal 命令。")
            return self._conversation_service.respond(principal=principal, source_platform=source_platform, **kwargs)
        session_id = kwargs["session_id"]
        if kwargs.get("message") is not None:
            request_id = kwargs.get("client_request_id")
            if request_id and self._conversation_service.trace(
                submitted_turn_id(principal, session_id, request_id), principal=principal,
            ) is not None:
                return self._conversation_service.respond(principal=principal, source_platform=source_platform, **kwargs)
            with self._goal_host.user_turn(principal, session_id):
                return self._conversation_service.respond(principal=principal, source_platform=source_platform, **kwargs)
        view = self._conversation_service.respond(principal=principal, source_platform=source_platform, **kwargs)
        self._goal_host.wake(principal, session_id)
        return view

    def _advance_goal(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> bool:
        self.authorize_entry(principal, "web", preflight=True)
        return self._conversation_service.continue_session_goal(principal, session_id)

    def session_goal(self, session_id: SessionId, *, principal: AuthenticatedPrincipal, command: str | None = None) -> SessionGoalView:
        self.authorize_entry(principal, "web", preflight=command is None)
        if session_id.startswith("child_") or self._session_goals is None or self._goal_host is None:
            raise ConversationOperationNotFound("会话 Goal 不可用")
        if command is None or command.strip().lower() == "/goal":
            return self._session_goals.get(principal, session_id)
        view = self._session_goals.command(principal, session_id, command)
        self._goal_host.wake(principal, session_id)
        return view

    def add_session_event_listener(self, listener: ConversationEventListener) -> None:
        """Attach an observer during host assembly, before serving requests."""
        self._conversation_service.add_session_event_listener(listener)

    def add_loop_feedback_provider(self, provider: LoopFeedbackProvider) -> None:
        self._conversation_service.add_loop_feedback_provider(provider)

    def conversation_trace(self, turn_id: str, *, principal):
        trace = self._conversation_service.trace(
            turn_id,
            principal=principal,
        )
        return trace if trace is not None and not trace.session_id.startswith("child_") else None

    def _authorize_metrics(self, principal: AuthenticatedPrincipal) -> None:
        decision = self._entry_policy_decision(principal, "web")
        if not decision.allowed:
            raise EntryPolicyDenied(decision.reason)

    def conversation_metrics(self, turn_id: str, *, step_no: int | None, principal: AuthenticatedPrincipal,
                             include_audit: bool) -> TurnMetricsView:
        self._authorize_metrics(principal)
        trace = self._conversation_service.trace(turn_id, principal=principal, audit_denial=False)
        if trace is None or trace.session_id.startswith("child_"):
            raise ConversationOperationNotFound("conversation turn not found")
        audit = self.tool_governance_store.load_turn_tool_audit if include_audit else None
        return project_turn_metrics(self._read_metrics_snapshot(trace, step_no=step_no, load_audit=audit))

    def conversation_session_metrics(self, session_id: SessionId, *, principal: AuthenticatedPrincipal,
                                     include_audit: bool) -> SessionMetricsView:
        self._authorize_metrics(principal)
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")
        traces = self._session_runs(principal=principal, session_id=session_id)
        audit = self.tool_governance_store.load_turn_tool_audit if include_audit else None
        return project_session_metrics(tuple(self._read_metrics_snapshot(t, load_audit=audit) for t in traces))

    def list_conversation_sessions(
        self, *, principal: AuthenticatedPrincipal,
    ) -> tuple[ConversationSessionSummary, ...]:
        self.authorize_entry(principal, "web", preflight=True)
        return tuple(session for session in self._conversation_service.list_sessions(principal=principal)
                     if not session.session_id.startswith("child_"))

    def conversation_session_history(
        self, session_id: SessionId, *, principal: AuthenticatedPrincipal,
    ) -> tuple[ConversationHistoryTurn, ...]:
        self.authorize_entry(principal, "web", preflight=True)
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("conversation session not found")
        return self._conversation_service.session_history(session_id, principal=principal)

    def steer_conversation_turn(self, turn_id: str, *, principal: AuthenticatedPrincipal, request):
        self.authorize_entry(principal, "web")
        trace = self.conversation_trace(turn_id, principal=principal)
        if trace is None:
            raise ConversationOperationNotFound("conversation turn not found")
        return self._conversation_service.steer_turn(turn_id, principal=principal, request=request)

    def decide_workspace_changes(self, *, principal: AuthenticatedPrincipal, **kwargs):
        self.authorize_entry(principal, "web")
        return self._conversation_service.decide_workspace_changes(principal=principal, **kwargs)

    def list_procedure_definitions(self):
        active_specs = {(spec.procedure_id, spec.version) for spec in PROCEDURE_CATALOG.all_specs()}
        return [
            row for row in self.procedure_definition_store.list_definitions()
            if (row["procedure_id"], row["version"]) in active_specs
        ]

    def set_procedure_deployment(self, procedure_id: str, **kwargs):
        try:
            PROCEDURE_CATALOG.get(procedure_id)
        except KeyError as exc:
            raise ValueError(f"Procedure is unavailable: {procedure_id}") from exc
        return self.procedure_definition_store.set_deployment(procedure_id, **kwargs)

    def get_procedure_deployment(self, procedure_id: str, environment: str = "default"):
        return self.procedure_definition_store.get_deployment(
            procedure_id,
            environment=environment,
        )

    def record_procedure_eval_run(self, procedure_id: str, version: str, **kwargs):
        return self.procedure_definition_store.record_eval_run(
            procedure_id=procedure_id,
            version=version,
            **kwargs,
        )

    def get_procedure_eval_gate_status(
        self,
        procedure_id: str,
        version: str,
        *,
        suite: str = "default",
    ) -> dict[str, object]:
        return self.procedure_definition_store.get_eval_gate_status(
            procedure_id,
            version,
            suite=suite,
        )

    def set_procedure_eval_policy(self, procedure_id: str, **kwargs):
        return self.procedure_definition_store.set_eval_policy(procedure_id, **kwargs)

    def evaluate_procedure_deployment_gate(
        self,
        procedure_id: str,
        version: str,
        **kwargs,
    ) -> dict[str, object]:
        return self.procedure_definition_store.evaluate_deployment_gate(
            procedure_id,
            version,
            **kwargs,
        )

    def dry_run_procedure(
        self,
        *,
        procedure_id: str,
        routing_key: str = "dry-run",
        spec_payload: dict[str, object] | None = None,
    ) -> dict[str, object]:
        """Validate and project a governed procedure without executing effects."""
        from dataclasses import asdict

        from personal_agent.capabilities.contracts.procedure import ProcedureDefinition
        from personal_agent.runtime.procedure_runtime import ProcedureSpecValidator

        try:
            spec = (
                ProcedureDefinition.from_definition_payload(spec_payload)
                if spec_payload is not None
                else self.procedure_definition_store.select_active_spec(
                    procedure_id,
                    registry=PROCEDURE_CATALOG,
                    routing_key=routing_key,
                )
            )
        except KeyError:
            return {"valid": False, "issues": [f"Procedure is unavailable: {procedure_id}"], "steps": []}
        if spec is None:
            return {
                "valid": False,
                "issues": ["procedure deployment is disabled"],
                "steps": [],
            }
        issues = []
        try:
            ProcedureSpecValidator().validate(spec)
        except ValueError as exc:
            issues.append(str(exc))
        steps = spec.project("dry-run")
        step_validation = (
            self.step_projection_validator.validate(steps) if steps else None
        )
        return {
            "valid": not issues and (step_validation is None or step_validation.valid),
            "procedure_id": spec.procedure_id,
            "procedure_version": spec.version,
            "issues": [
                *issues,
                *(step_validation.issues if step_validation else []),
            ],
            "warnings": [
                *(step_validation.warnings if step_validation else []),
            ],
            "steps": [asdict(step) for step in steps],
            "eval_gate": self.procedure_definition_store.evaluate_deployment_gate(
                spec.procedure_id,
                spec.version,
            ),
        }

    def list_execution_artifacts(
        self,
        run_id: str,
        *,
        kind: str | None = None,
        step_id: str | None = None,
        limit: int = 50,
    ):
        return self.execution_replay_store.list_artifacts(
            run_id,
            kind=kind,
            step_id=step_id,
            limit=limit,
        )

    def get_execution_artifact(self, artifact_id: str):
        return self.execution_replay_store.get_artifact(artifact_id)

    def redact_execution_artifact(
        self, artifact_id: str, *, keys: set[str] | None = None
    ):
        return self.execution_replay_store.redact_artifact(artifact_id, keys=keys)

    def purge_expired_execution_artifacts(self, *, limit: int = 1000) -> int:
        return self.execution_replay_store.purge_expired_artifacts(limit=limit)

    def list_replay_runs(self, run_id: str, limit: int = 50):
        return self.execution_replay_store.list_replay_runs(run_id, limit=limit)

    # ---- digest / intent (formerly RuntimeEntryMixin) ----

    # ---- admin / maintenance (formerly RuntimeAdminMixin) ----

    def health(self) -> dict[str, object]:
        return {"status": "ok"}


__all__ = ["AgentRuntime"]
