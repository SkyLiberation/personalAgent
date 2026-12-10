from __future__ import annotations

from personal_agent.infra.artifact_ripgrep import RipgrepArtifactSearch

from functools import partial
import logging
from typing import TYPE_CHECKING

from urllib.parse import urlparse

from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.policy import EntryPolicyDenied, EntrySource, PolicyDecision, PolicyDecisionEvent, PolicyInput
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, SessionId, TurnId
from personal_agent.kernel.contracts.agent import AgentGovernance, SubagentProfile
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.langsmith_tracing import configure_langsmith_environment
from personal_agent.kernel.observability import PolicyDecisionRecorder
from personal_agent.infra.structured_model import build_structured_model_client
from personal_agent.infra.session_model_catalog import build_session_model_catalog
from personal_agent.kernel.prompts import create_prompt_catalog
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.governance.policy import PolicyEngine, PolicyRules
from personal_agent.infra.storage.postgres_tool_governance_store import (
    PostgresToolGovernanceStore,
)
from personal_agent.infra.storage.postgres_agent_trace_store import (
    PostgresAgentTraceStore,
)
from personal_agent.infra.storage.postgres_agent_run_store import PostgresAgentRunStore
from personal_agent.governance import ToolExecutor
from personal_agent.orchestration.mcp_bindings import MCPToolSource
from personal_agent.orchestration.workspace_changes import bind_workspace_changes
from personal_agent.orchestration.workspace_sandbox import WorkspaceSandbox
from personal_agent.application.workspace.sandbox import SandboxBusy, SandboxModeChange, SandboxModeUnavailable, SandboxModeView
from personal_agent.infra.workspace.directories import WorkspaceUnavailable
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
from personal_agent.capabilities.inventory import (
    A2AAssemblyDefinition,
)
from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.capture import CaptureService
from personal_agent.application.conversation import (
    DecisionPreparer,
    ConversationService,
    LoopBudgetPolicy,
)
from personal_agent.application.conversation.budget import ConversationBudget
from personal_agent.application.conversation.child_budget import ChildWorkBudget
from personal_agent.application.conversation.bash_authorization import delegated_bash_parent
from personal_agent.application.conversation.deferred_authorization import DeferredWorkAuthorization
from personal_agent.application.conversation.deferred_controls import deferred_control_definitions
from personal_agent.application.conversation.deferred_runtime import DeferredConversation
from personal_agent.application.conversation.local_tools import conversation_tool_definitions
from personal_agent.application.conversation.model_history import LoopFeedbackProvider
from personal_agent.application.conversation.model_invocations import read_model_attempt_wire, read_model_request, read_model_response
from personal_agent.application.conversation.session_inbox import SessionInput
from personal_agent.application.conversation.session_model import SessionModels
from personal_agent.application.conversation.todo_tools import todo_for_turn
from personal_agent.application.conversation.observation.session_observation import ObservedTurn, SessionObservation, project_observed_turn
from personal_agent.application.conversation.observation.diagnostics import ConversationDiagnostics
from personal_agent.application.conversation.observation.task_outcome import TaskOutcomePage, TaskOutcomes
from personal_agent.application.conversation.injected_context import TEAM_PRODUCER, ContextFact, InjectedContext, ProducerId
from personal_agent.application.conversation.errors import (
    ConversationInputError, ConversationOperationConflict, ConversationOperationNotFound,
)
from personal_agent.application.conversation.models import ConversationSessionSummary, ConversationTurnView
from personal_agent.application.conversation.plan_mode import PlanModeCommand, PlanModeSelection, PlanReviewVote
from personal_agent.application.conversation.approvals import ApprovalDecision, ApprovalDecisionReceipt
from personal_agent.orchestration.capability_inventory import (
    build_runtime_capability_inventory,
)
from personal_agent.orchestration.deferred_host import DeferredHost
from personal_agent.orchestration.goal_host import GoalRoundHost
from personal_agent.orchestration.session_drive import SessionDrive
from personal_agent.application.conversation.session_goal import SessionGoalService, SessionGoalView, is_goal_command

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
        skill_catalog: "SkillCatalog | None" = None,
        host_web_sessions: bool = False,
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
        self.agent_trace_store = PostgresAgentTraceStore(settings.postgres_url)
        self._policy_decisions = PolicyDecisionRecorder(
            self.tool_governance_store.record_policy_decision
        )
        self.artifact_service = ArtifactService(settings, prompts=self._prompts)
        self._structured_client = build_structured_model_client(
            settings.structured,
            settings.langsmith,
            prompts=self._prompts,
        )
        self._session_model_catalog = build_session_model_catalog(settings, prompts=self._prompts)
        conversation_root = self.settings.data_dir / "conversation_journal"
        conversation_journal = SqliteInteractionJournal(conversation_root)
        self._workspace_sandbox = WorkspaceSandbox(settings.data_dir, settings.workspace_sandbox_config_path,
                                                  conversation_journal)
        sandbox_policies = self._workspace_sandbox.policies
        bash_authorization = self._workspace_sandbox.bash_authorization
        self.session_models = SessionModels(conversation_journal, self._session_model_catalog,
                                            partial(self.authorize_entry, source_platform="web", preflight=True))
        self._session_goals = (
            SessionGoalService(conversation_journal.session_goal_store(), prompts=self._prompts)
            if host_web_sessions and settings.web.session_goal == "enabled"
            else None
        )
        self._goal_host = GoalRoundHost(self._session_goals, self._advance_goal) if self._session_goals else None
        loop_policy = LoopBudgetPolicy(**self.settings.interaction_loop.model_dump())
        conversation_budget = ConversationBudget(loop_policy, conversation_journal, bash_authorization)
        deferred = DeferredConversation(conversation_journal, settings.deferred_work, conversation_budget)

        def entry_allowed(principal: AuthenticatedPrincipal, platform: str) -> bool:
            return self._entry_policy_decision(principal, platform).allowed

        deferred_authorization = DeferredWorkAuthorization(conversation_journal, entry_allowed=entry_allowed)

        from personal_agent.orchestration.deferred_tool_access import DeferredToolAccess
        from personal_agent.orchestration.deferred_workspace import DeferredWorkspace

        workspace_grants = DeferredWorkspace(settings.deferred_work, conversation_journal)
        deferred_tools = DeferredToolAccess(settings.deferred_work, workspace_grants, deferred.parent_trace,
            partial(delegated_bash_parent, authorization=bash_authorization, journal=conversation_journal),
            team_enabled=settings.deferred_work.local_agents and settings.conversation_tools.enables("agent_teams"))
        if settings.deferred_work.workspace_dir is not None and self._workspace_sandbox.approval_binding is not None:
            raise ValueError("共享子任务写入与独立工作区确认不能指向同一运行配置")
        self._tool_executor = ToolExecutor(
            prompts=self._prompts,
            audit_sink=self.tool_governance_store,
            policy_engine=self._policy_engine,
            policy_decisions=self._policy_decisions,
            authorize_dispatch=deferred_tools.authorize,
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
        bash_execution = None
        bash_service = None
        bash_jobs = None
        if (self.settings.retrieval_experiment_config_path is not None
                and bash_authorization is not None):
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
        if bash_authorization is not None:
            bash_profile = bash_authorization.execution_profile()
        if bash_profile is not None:
            from personal_agent.application.bash_execution.service import BashExecutionService
            from personal_agent.application.conversation.execution_records import BashExecutionRecords
            from personal_agent.infra.bash_execution.backend import NativeBashExecutionBackend
            from personal_agent.tools.bash import build_bash_job_tools, build_bash_tool
            from personal_agent.infra.bash_execution.jobs import SqliteBashBackgroundJobs

            bash_execution = NativeBashExecutionBackend(
                work_root=self.settings.data_dir / "bash_execution_jobs",
                profile=bash_profile, policies=sandbox_policies,
                directories=self._workspace_sandbox.directories, prompts=self._prompts,
                foreground_cancellation=deferred_tools.bash_cancellation,
            )
            if not bash_execution.available:
                logger.warning("Native Bash sandbox runner unavailable")
        if bash_execution is not None:
            if bash_profile.allow_background:
                bash_jobs = SqliteBashBackgroundJobs(self.settings.data_dir / "bash_jobs.sqlite3")
            bash_service = BashExecutionService(
                artifacts=self.artifact_service, journal=BashExecutionRecords(conversation_journal, jobs=bash_jobs,
                    authorization=bash_authorization), execution=bash_execution,
                profile=bash_profile.model_copy(update={"allow_background": False}) if not bash_execution.available else bash_profile,
                prompts=self._prompts,
                jobs=bash_jobs, parent_for=deferred.parent_for, enqueue=conversation_journal.enqueue,
                reserve=deferred.reserve,
                deadline_for=lambda parent: (conversation_journal.budget_limits(parent) or deferred.limits(parent)).deadline_at,
                is_parent_closed=deferred_authorization.bash_parent_closed, authorize_job=deferred_authorization.authorize_job,
                max_background_workers=settings.deferred_work.max_job_workers,
            )
            self._tool_executor.register(build_bash_tool(bash_service, prompts=self._prompts))
            if bash_service.background_enabled:
                for definition in build_bash_job_tools(bash_service, prompts=self._prompts):
                    self._tool_executor.register(definition)
        self._bash_backend = bash_execution
        self._sandbox_bash_jobs = bash_jobs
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
        from personal_agent.application.conversation.workspace_file_tools import WorkspaceFileContribution
        from personal_agent.application.workspace.files import WorkspaceFiles
        from personal_agent.infra.workspace.files import LocalWorkspaceFiles
        from personal_agent.orchestration.conversation_tools import bind_child_tool_access, bind_parent_tool_access, bind_tool_step_handlers

        answer_result = DirectAnswerResult(self.settings.answer_result)
        workspace_changes, self._close_workspace_tools = bind_workspace_changes(
            settings, mcp_sources, policy=self._policy_engine, decisions=self._policy_decisions,
            audit=self.tool_governance_store, journal=conversation_journal, prompts=self._prompts,
            binding=self._workspace_sandbox.approval_binding, policies=sandbox_policies,
        )
        workspace_files = None
        if self._workspace_sandbox.deployment.bindings:
            workspace_files = WorkspaceFileContribution(
                files=WorkspaceFiles(LocalWorkspaceFiles(settings.data_dir / "workspace_observations.sqlite3")),
                policies=sandbox_policies, journal=conversation_journal,
                directory=self._workspace_sandbox.file_directory, prompts=self._prompts,
                before_edit=self._close_persistent_for_scope,
            )
            for definition in workspace_files.definitions:
                self._tool_executor.register(definition)
        self._workspace_files = workspace_files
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
        self.diagnostics = ConversationDiagnostics(
            authorize=self._authorize_diagnostics, read_turn=conversation_journal.get,
            read_revision=conversation_journal.get_revision, session_runs=conversation_journal.session_runs,
            load_request=partial(read_model_request, model_originals),
            load_response=partial(read_model_response, model_originals),
            load_wire=partial(read_model_attempt_wire, model_originals),
            load_audit=self.tool_governance_store.load_turn_tool_audit, prompts=self._prompts,
        )
        self._continuable_agents = None
        execution_model_capacity_valid = all(
            model.capacity is not None
            and model.capacity.provider_host == urlparse(model.base_url or "").hostname
            and model.capacity.model == model.model
            for model in (settings.openai, settings.structured)
        )
        local_profile = None
        if settings.deferred_work.local_agents or settings.gpt_researcher_a2a.enabled:
            from personal_agent.application.delegation import ContinuableAgents
            from personal_agent.infra.storage.postgres_continuable_agent_store import PostgresContinuableAgentStore
            from personal_agent.orchestration.local_child_agent import LocalChildAgent

            config = settings.deferred_work
            child_store = PostgresContinuableAgentStore(settings.postgres_url)
            child_budget = ChildWorkBudget(deferred, conversation_journal, config, loop_policy,
                output_keys=workspace_grants.storage_keys)
            child_bash_authorization = bash_authorization if deferred_tools.inherits_parent_tools else None

            def build_child(activation, checkpoint):
                return ConversationService(self._structured_client,
                    tool_handlers_factory=partial(bind_tool_step_handlers, tools=self._tool_executor,
                        artifacts=self.artifact_service,
                        journal=conversation_journal, skill=None, workspace=None, prompts=self._prompts,
                        sandbox_policies=sandbox_policies, profile=settings.conversation_tools),
                    durable_tools=ConversationDurableTools(journal=conversation_journal, artifact_port=self.artifact_service,
                        experiment_deployment=None, bash_authorization=child_bash_authorization, prompts=self._prompts,
                        bash_jobs=bash_jobs, sandbox_policies=sandbox_policies),
                    prompts=self._prompts, policy_decisions=self._policy_decisions,
                    tool_port=self._tool_executor, artifact_port=self.artifact_service,
                    journal=conversation_journal, model_originals=model_originals,
                    budget=ConversationBudget(child_budget.policy, conversation_journal, child_bash_authorization),
                    bash_authorization=child_bash_authorization,
                    experiment_model_capacity_valid=execution_model_capacity_valid,
                    answer_result=answer_result,
                    tool_profile=settings.conversation_tools,
                    tool_access=bind_child_tool_access(activation, checkpoint, tools=self._tool_executor,
                        access=deferred_tools),
                    runtime_checkpoint=checkpoint,
                )

            local_agent = LocalChildAgent(journal=conversation_journal, workspace=workspace_grants,
                tool_access=deferred_tools, artifacts=self.artifact_service, build_conversation=build_child, is_closed=child_store.is_closed,
                parent_closed=deferred_authorization.parent_closed)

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
                enqueue=conversation_journal.enqueue, reserve=child_budget.reserve, settle=child_budget.settle,
                is_parent_closed=deferred_authorization.parent_closed, max_workers=config.max_active_agents)
        self._local_child_profile = local_profile

        background_bash = bash_service if bash_service is not None and bash_service.background_enabled else None
        hosts_deferred_work = self._continuable_agents is not None or background_bash is not None
        if hosts_deferred_work:
            team = None
            if deferred_tools.team_enabled:
                from personal_agent.application.conversation.team_messaging import TeamMessaging
                from personal_agent.application.conversation.team_tools import TeamAccess, team_definitions
                from personal_agent.infra.storage.sqlite_team_tasks import SqliteTeamTasks

                team = TeamAccess(partial(deferred_tools.team_member, parent_for=deferred.parent_for),
                                  TeamMessaging(child_store, conversation_journal))
                team_tasks = SqliteTeamTasks(conversation_root / "team_tasks.sqlite3")
                for definition in team_definitions(team_tasks, team, self._prompts):
                    self._tool_executor.register(definition)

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
                    team=team,
                    requires_workspace_scope=settings.deferred_work.workspace_dir is not None,
                    deadline_for=lambda parent: (conversation_journal.budget_limits(parent) or deferred.limits(parent)).deadline_at,
                    prompts=self._prompts):
                self._tool_executor.register(definition)

        parent_tool_access = bind_parent_tool_access(
            tools=self._tool_executor, workspace=workspace_grants, session_goals=self._session_goals)

        self._conversation_service = ConversationService(
            self._structured_client,
            interaction_channel_available=lambda principal, platform: platform == "web" and entry_allowed(principal, platform),
            session_model_catalog=self._session_model_catalog,
            tool_handlers_factory=partial(bind_tool_step_handlers, tools=self._tool_executor,
                                          artifacts=self.artifact_service,
                                          journal=conversation_journal, skill=skill_tools,
                                          workspace=workspace_changes, prompts=self._prompts,
                                          workspace_files=workspace_files,
                                          sandbox_policies=sandbox_policies,
                                          session_goals=self._session_goals,
                                          profile=settings.conversation_tools),
            durable_tools=ConversationDurableTools(
                journal=conversation_journal, artifact_port=self.artifact_service,
                experiment_deployment=experiment_deployment, bash_authorization=bash_authorization,
                prompts=self._prompts,
                bash_jobs=bash_jobs,
                workspace_files=workspace_files,
                sandbox_policies=sandbox_policies,
            ),
            deferred=deferred if hosts_deferred_work else None,
            tool_access=parent_tool_access if settings.deferred_work.workspace_dir is not None else None,
            prompts=self._prompts,
            policy_decisions=self._policy_decisions,
            tool_port=self._tool_executor,
            artifact_port=self.artifact_service,
            workspace_changes=workspace_changes,
            budget=conversation_budget,
            journal=conversation_journal,
            model_originals=model_originals,
            experiment_deployment=experiment_deployment,
            experiment_completion=experiment_completion,
            bash_authorization=bash_authorization,
            answer_result=answer_result,
            tool_profile=settings.conversation_tools,
            skill_tools=skill_tools,
            session_goals=self._session_goals,
            context_hooks_factory=partial(
                bind_history_context, journal=conversation_journal, artifacts=self.artifact_service,
                prompts=self._prompts,
            ) if self.artifact_service is not None and self._structured_client is not None else None,
            experiment_model_capacity_valid=execution_model_capacity_valid,
            action_diagnostics_reveal_field_names=(
                self.settings.action_diagnostics_reveal_field_names
            ),
        )
        self._conversation_journal = conversation_journal
        project = partial(
            project_observed_turn, read_artifact=self.artifact_service.resource_item,
            read_todo=partial(todo_for_turn, journal=conversation_journal),
        )
        cursors = conversation_journal.observation.cursors
        self._session_observation = SessionObservation(conversation_journal.observation, cursors=cursors, project=project)
        self._task_outcomes = TaskOutcomes(conversation_journal.task_outcomes, cursors, project)
        self._session_drive = SessionDrive(conversation_journal, self._conversation_service, self.artifact_service,
            self._session_goals, entry_allowed=entry_allowed)
        self._deferred_host = None
        if host_web_sessions or hosts_deferred_work:
            self._deferred_host = DeferredHost(ready=self._session_drive.ready, advance=self._advance_deferred_session,
                                                agents=self._continuable_agents, bash=background_bash)
        for source in mcp_sources:
            self._tool_executor.register_source(source)
        self._mcp_sources = mcp_sources

    def close(self) -> None:
        if self._goal_host is not None:
            self._goal_host.close()
        if self._deferred_host is not None:
            self._deferred_host.close()
        self._tool_executor.close()
        if self._close_workspace_tools is not None:
            self._close_workspace_tools()
        if self._bash_backend is not None:
            self._bash_backend.close_persistent()

    def startup(self) -> None:
        if self._deferred_host is not None:
            self._deferred_host.start()

    @property
    def agent_gateway(self) -> AgentGateway:
        return self._agent_gateway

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
        message = kwargs.get("message")
        if message is not None and (source_platform == "web" or is_goal_command(message.content)):
            raise ConversationInputError("请使用会话输入入口或 Web Goal 命令入口。")
        try:
            return self._conversation_service.respond(principal=principal, source_platform=source_platform, **kwargs)
        finally:
            if source_platform == "web":
                self._wake_session(principal, kwargs["session_id"])

    def _wake_session(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None:
        if self._deferred_host is not None:
            self._deferred_host.wake()
        if self._goal_host is not None:
            self._goal_host.wake(principal, session_id)

    def set_web_turn_stopping(self, callback) -> None:
        self._session_drive.set_turn_stopping(callback)

    def bind_session_context_producer(self, producer: ProducerId):
        """Give a trusted host component a writer with a fixed source identity."""
        if producer == TEAM_PRODUCER:
            raise ValueError("团队消息来源由会话运行时保留")
        def inject(principal: AuthenticatedPrincipal, session_id: SessionId, fact: ContextFact):
            self.authorize_entry(principal, "web")
            if session_id.startswith("child_"):
                raise ConversationOperationNotFound("会话不存在")
            return self._conversation_journal.inject_context(principal, session_id,
                InjectedContext(producer=producer, **fact.model_dump()),
                goal_session_exists=self._session_drive.has_goal(principal, session_id))
        return inject

    def submit_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, item: SessionInput):
        self.authorize_entry(principal, "web")
        receipt = self._session_drive.submit(principal, session_id, item)
        if receipt.state == "queued":
            self._wake_session(principal, session_id)
        return receipt

    def stop_web_turn(self, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: TurnId) -> ConversationTurnView:
        self.authorize_entry(principal, "web")
        result = self._conversation_service.stop_web_turn(principal, session_id, turn_id)
        self._wake_session(principal, session_id)
        return result

    def set_plan_mode(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                      command: PlanModeCommand) -> PlanModeSelection:
        self.authorize_entry(principal, "web")
        if command.action == "enter" and self.settings.answer_result.test_mode:
            raise ConversationOperationConflict("当前配置没有可回交规划决定的交互入口")
        result = self._session_drive.set_plan_mode(principal, session_id, command)
        if result.target_turn_id is not None and result.state != "refused":
            self._wake_session(principal, session_id)
        return result

    def session_inputs(self, principal: AuthenticatedPrincipal, session_id: SessionId, *, after: int, limit: int):
        self.authorize_entry(principal, "web", preflight=True)
        return self._conversation_journal.session_inputs(principal, session_id, after=after, limit=limit,
            goal_session_exists=self._session_drive.has_goal(principal, session_id))

    def session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str):
        self.authorize_entry(principal, "web", preflight=True)
        item = self._conversation_journal.session_input(principal, session_id, request_id)
        if item is None:
            raise ConversationOperationNotFound("输入不存在")
        return item

    def withdraw_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str):
        self.authorize_entry(principal, "web")
        receipt = self._conversation_journal.withdraw_session_input(principal, session_id, request_id)
        self._wake_session(principal, session_id)
        return receipt

    def observe_session(self, principal: AuthenticatedPrincipal, session_id: SessionId, cursor: str | None):
        self.authorize_entry(principal, "web", preflight=True)
        return self._session_observation.frame(principal, session_id, cursor)

    async def wait_session(self, principal: AuthenticatedPrincipal, session_id: SessionId):
        self.authorize_entry(principal, "web", preflight=True)
        idle = await self._session_observation.wait(principal, session_id)
        self.authorize_entry(principal, "web", preflight=True)
        return idle

    def read_task_outcome(self, task: ParentTaskBinding, *, at: str | None, after: str | None,
                          limit: int) -> TaskOutcomePage:
        self.authorize_entry(task.principal, "web", preflight=True)
        return self._task_outcomes.read(task, at=at, after=after, limit=limit)

    def subscribe_session(self, principal: AuthenticatedPrincipal, session_id: SessionId, hint):
        return self._session_observation.subscribe(principal, session_id, hint)

    def observation_sessions(self, principal: AuthenticatedPrincipal):
        self.authorize_entry(principal, "web", preflight=True)
        return self._conversation_journal.observation.sessions(principal)

    def observation_beginning(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> str:
        return self._session_observation.beginning(principal, session_id)

    def _advance_goal(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> bool:
        self.authorize_entry(principal, "web", preflight=True)
        return self._session_drive.advance(principal, session_id, goal=True)

    def _advance_deferred_session(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> bool:
        advanced = self._session_drive.advance(principal, session_id)
        if self._goal_host is not None:
            self._goal_host.wake(principal, session_id)
        return advanced

    @property
    def session_goal_enabled(self) -> bool:
        return self._session_goals is not None

    def session_goal(self, session_id: SessionId, *, principal: AuthenticatedPrincipal, command: str | None = None) -> SessionGoalView:
        self.authorize_entry(principal, "web", preflight=command is None)
        if session_id.startswith("child_") or self._session_goals is None or self._goal_host is None:
            raise ConversationOperationNotFound("会话 Goal 不可用")
        if command is None or command.strip().lower() == "/goal":
            return self._session_goals.get(principal, session_id)
        view = self._session_goals.command(principal, session_id, command)
        self._goal_host.wake(principal, session_id)
        return view

    def add_decision_preparer(self, preparer: DecisionPreparer) -> None:
        self._conversation_service.add_decision_preparer(preparer)

    def observed_turn_revision(self, scope: ExecutionScope, revision: int):
        self.authorize_entry(scope.principal, "web", preflight=True)
        trace = self._conversation_journal.get_revision(scope.turn_id, revision)
        if trace is not None and (trace.principal, trace.session_id) == (scope.principal, scope.session_id):
            return trace
        return None

    def add_loop_feedback_provider(self, provider: LoopFeedbackProvider) -> None:
        self._conversation_service.add_loop_feedback_provider(provider)

    def conversation_trace(self, turn_id: str, *, principal):
        trace = self._conversation_service.trace(
            turn_id,
            principal=principal,
        )
        return trace if trace is not None and not trace.session_id.startswith("child_") else None

    def _authorize_diagnostics(self, principal: AuthenticatedPrincipal) -> None:
        decision = self._entry_policy_decision(principal, "web")
        if not decision.allowed:
            raise EntryPolicyDenied(decision.reason)

    def list_conversation_sessions(
        self, *, principal: AuthenticatedPrincipal,
    ) -> tuple[ConversationSessionSummary, ...]:
        self.authorize_entry(principal, "web", preflight=True)
        return tuple(session for session in self._conversation_service.list_sessions(principal=principal)
                     if not session.session_id.startswith("child_"))

    def conversation_session_history(
        self, session_id: SessionId, *, principal: AuthenticatedPrincipal,
    ) -> tuple[ObservedTurn, ...]:
        self.authorize_entry(principal, "web", preflight=True)
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("conversation session not found")
        return self._session_observation.history(principal, session_id)

    def answer_plan_review(self, *, principal: AuthenticatedPrincipal, session_id: SessionId,
                           turn_id: TurnId, request_id: str, vote: PlanReviewVote):
        self.authorize_entry(principal, "web")
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("轮次不存在")
        scope = ExecutionScope(principal=principal, turn_id=turn_id, session_id=session_id)
        result = self._conversation_journal.resolve_plan_review(scope, request_id, vote,
            channel_available=self._conversation_service.question_channel_open(principal, "web"))
        self._wake_session(principal, session_id)
        return result

    def answer_question(self, *, principal: AuthenticatedPrincipal, session_id: SessionId,
                        turn_id: TurnId, request_id: str, answer: str):
        self.authorize_entry(principal, "web")
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("轮次不存在")
        result = self._conversation_service.answer_question(
            principal=principal, session_id=session_id, turn_id=turn_id, request_id=request_id, answer=answer,
        )
        self._wake_session(principal, session_id)
        return result

    def decide_approval(self, *, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: TurnId,
                        request_id: str, command_digest: str, decision: ApprovalDecision) -> ApprovalDecisionReceipt:
        self.authorize_entry(principal, "web")
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("轮次不存在")
        result = self._conversation_service.decide_approval(principal=principal, session_id=session_id, turn_id=turn_id,
            request_id=request_id, command_digest=command_digest, decision=decision)
        self._wake_session(principal, session_id)
        return result

    def session_sandbox_mode(
        self, session_id: SessionId, *, principal: AuthenticatedPrincipal, change: SandboxModeChange | None = None,
    ) -> SandboxModeView:
        self.authorize_entry(principal, "web", preflight=change is None)
        self._conversation_journal.require_session(principal, session_id)
        policies = self._workspace_sandbox.policies
        view = policies.view(principal, session_id)
        if view is None or session_id.startswith("child_"):
            raise ConversationOperationNotFound("该会话未绑定沙箱")
        if change is None:
            return view
        return policies.change(principal, session_id, change,
                               stop_idle_work=lambda: self._retire_sandbox_work(principal, session_id))

    def close_task_workspace(self, session_id: SessionId, *, principal: AuthenticatedPrincipal) -> None:
        self.authorize_entry(principal, "web")
        self._conversation_journal.require_session(principal, session_id)
        sandbox = self._workspace_sandbox
        binding = sandbox.policies.binding_for(principal, session_id)
        task = sandbox.directories.task(binding) if binding is not None else None
        if session_id.startswith("child_") or task is None or self._workspace_files is None:
            raise ConversationOperationNotFound("该会话未绑定任务盘")
        with sandbox.policies.exclusive(principal, session_id):
            self._retire_sandbox_work(principal, session_id)
            try:
                task.close(self._workspace_files.forget_workspace)
            except WorkspaceUnavailable as error:
                raise SandboxModeUnavailable(str(error)) from error

    def _retire_sandbox_work(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None:
        jobs = self._sandbox_bash_jobs
        if jobs is not None and any(
            job.source.parent.principal == principal and job.source.parent.session_id == session_id
            and job.dispatched and (job.receipt is None or job.status == "unknown")
            for job in jobs.execution_candidates()
        ):
            raise SandboxBusy("有 Bash 作业正在执行或退出状态未知")
        if self._bash_backend is not None and self._bash_backend.has_unsettled_execution(principal, session_id):
            raise SandboxBusy("有 Bash 命令尚未确认退出")
        self._close_persistent_for_session(principal, session_id)

    def _close_persistent_for_scope(self, scope: ExecutionScope) -> None:
        if scope.session_id is not None:
            self._retire_sandbox_work(scope.principal, scope.session_id)

    def _close_persistent_for_session(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None:
        backend = self._bash_backend
        if backend is not None and (binding := backend.profile.workspace_binding) is not None:
            if binding.principal == principal and binding.session_id == session_id:
                backend.close_persistent()

    # ---- digest / intent (formerly RuntimeEntryMixin) ----

    # ---- admin / maintenance (formerly RuntimeAdminMixin) ----

    def health(self) -> dict[str, object]:
        return {"status": "ok"}


__all__ = ["AgentRuntime"]
