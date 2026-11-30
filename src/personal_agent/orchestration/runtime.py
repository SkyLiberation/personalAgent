from __future__ import annotations

from personal_agent.infra.artifact_ripgrep import RipgrepArtifactSearch

from functools import partial
import json
import logging
from typing import TYPE_CHECKING

from langchain_core.tools import BaseTool
from urllib.parse import urlparse

from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.policy import EntryPolicyDenied, EntrySource, PolicyDecisionEvent, PolicyInput
from personal_agent.kernel.contracts.goal import ConversationGoalMode
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope
from personal_agent.kernel.langsmith_tracing import configure_langsmith_environment
from personal_agent.kernel.models import (
    KnowledgeNote,
    NoteBody,
    NoteSource,
    ReviewCard,
)
from personal_agent.kernel.observability import PolicyDecisionRecorder
from personal_agent.infra.structured_model import build_structured_model_client
from personal_agent.kernel.prompts import create_prompt_catalog
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.memory.graphiti.store import GraphitiStore
from personal_agent.memory import MemoryFacade
from personal_agent.application.knowledge import KnowledgeConsolidationUseCase
from personal_agent.application.insight import KnowledgeGapAnalyzer, KnowledgeGapUseCase
from personal_agent.governance.policy import PolicyEngine, PolicyRules
from personal_agent.infra.storage.postgres_memory_store import PostgresMemoryStore
from personal_agent.infra.storage.postgres_research_store import PostgresResearchStore
from personal_agent.infra.storage.postgres_tool_governance_store import (
    PostgresToolGovernanceStore,
)
from personal_agent.infra.storage.postgres_worker_queue_store import (
    PostgresWorkerQueueStore,
)
from personal_agent.infra.storage.postgres_knowledge_store import PostgresKnowledgeStore
from personal_agent.infra.storage.postgres_knowledge_lifecycle_store import (
    PostgresKnowledgeLifecycleStore,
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
from personal_agent.orchestration.mcp_bindings import register_mcp_tools
from personal_agent.orchestration.workspace_changes import bind_workspace_changes
from personal_agent.tools import (
    build_capture_text_tool,
    build_capture_upload_tool,
    build_capture_url_tool,
    build_consolidate_knowledge_tool,
    build_enterprise_knowledge_search_tool,
    build_graph_search_tool,
    build_write_artifact_tool,
    build_retrieval_experiment_tool,
    build_inspect_knowledge_gaps_tool,
    build_verify_interaction_draft_tool,
    build_list_recent_notes_tool,
    build_get_note_tool,
    build_find_similar_notes_tool,
    build_update_note_tool,
    build_supersede_note_tool,
    build_mark_note_deprecated_tool,
    build_mark_notes_conflicted_tool,
    build_raw_wiki_search_tools,
    build_inspect_worker_queue_tool,
    build_retry_worker_task_tool,
    build_review_digest_tool,
    build_create_research_subscription_tool,
    build_research_initialize_state_tool,
    build_research_prepare_run_tool,
    build_research_run_loop_tool,
    build_research_synthesize_digest_tool,
    build_research_verify_digest_tool,
    build_list_research_subscriptions_tool,
    build_update_research_subscription_tool,
    build_pause_research_subscription_tool,
    build_resume_research_subscription_tool,
    build_run_research_subscription_now_tool,
    build_list_research_runs_tool,
    build_get_research_digest_tool,
    build_submit_research_feedback_tool,
    build_save_research_event_tool,
    build_web_search_tool,
    build_web_read_tool,
)
from personal_agent.agents import AgentGateway, GPTResearcherA2AAdapter
from personal_agent.infra.storage.model_invocation_originals import FileModelInvocationOriginals
from personal_agent.infra.storage.sqlite_conversation_journal import SqliteInteractionJournal
from personal_agent.planning.step_projection_validator import StepProjectionValidator
from personal_agent.runtime.procedure_runtime import (
    PROCEDURE_CATALOG,
    ProcedureMaterializer,
    ProcedureRuntime,
)
from personal_agent.capabilities.inventory import (
    A2AAssemblyDefinition,
)
from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.capture.ingestion_pipeline import IngestionPipeline
from personal_agent.application.conversation import (
    ConversationEventListener,
    ConversationService,
    LoopBudgetPolicy,
)
from personal_agent.application.conversation.knowledge_reading import (
    ConversationKnowledgeReadAdapter,
)
from personal_agent.application.conversation.budget import ConversationBudget
from personal_agent.application.conversation.model_history import LoopFeedbackProvider
from personal_agent.orchestration.runtime_admin import _protected_eval_graph_group_ids
from personal_agent.orchestration.capability_inventory import (
    build_runtime_capability_inventory,
)
from personal_agent.infra.runtime_llm import LlmClient
from personal_agent.application.runtime_results import (
    CaptureResult,
    DigestResult,
    ResetResult,
)
from personal_agent.application.review import DigestFormatter, ReviewDigestUseCase
from personal_agent.application.knowledge_lifecycle import KnowledgeLifecycleService
from personal_agent.application.research import (
    ResearchLimits,
    ResearchFeedback,
    ResearchService,
    ResearchSubscriptionRecord,
)
from personal_agent.application.knowledge import (
    IngestKnowledgeResult,
    LLMClaimGroundingJudge,
    LLMClaimRelationJudge,
    LLMSemanticClaimExtractor,
    LLMSemanticEvidenceExtractor,
    KnowledgeService,
)
from personal_agent.application.research.extraction import (
    StructuredResearchEventExtractor,
)
from personal_agent.infra.storage.postgres_debug_reset_store import (
    PostgresDebugResetStore,
    clear_upload_files,
)
from personal_agent.application.verifier import create_answer_verifier

if TYPE_CHECKING:
    from personal_agent.application.capture import CaptureService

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
        store: PostgresMemoryStore,
        graph_store: GraphitiStore,
        capture_service: "CaptureService | None" = None,
        *, prompts: PromptCatalog | None = None,
        mcp_tools: tuple[BaseTool, ...] = (),
        session_event_listeners: tuple[ConversationEventListener, ...] = (),
    ) -> None:
        if not settings.postgres_url:
            raise ValueError(
                "PERSONAL_AGENT_POSTGRES_URL is required for business persistence."
            )
        self.settings = settings
        self._prompts = prompts if prompts is not None else create_prompt_catalog(settings.prompt_language)
        configure_langsmith_environment(settings.langsmith)
        self.store = store
        self.graph_store = graph_store
        self._policy_engine = PolicyEngine(_policy_rules_from_settings(settings), prompts=self._prompts)
        self.tool_governance_store = PostgresToolGovernanceStore(settings.postgres_url)
        self.procedure_definition_store = PostgresProcedureDefinitionStore(
            settings.postgres_url
        )
        self.agent_trace_store = PostgresAgentTraceStore(settings.postgres_url)
        self.execution_replay_store = PostgresExecutionReplayStore(
            settings.postgres_url
        )
        self.worker_queue_store = PostgresWorkerQueueStore(settings.postgres_url)
        self.research_store = PostgresResearchStore(
            settings.postgres_url,
            worker_queue=self.worker_queue_store,
        )
        self.knowledge_service = KnowledgeService(
            PostgresKnowledgeStore(settings.postgres_url, settings.data_dir)
        )
        self.knowledge_lifecycle_service = KnowledgeLifecycleService(
            PostgresKnowledgeLifecycleStore(settings.postgres_url)
        )
        self._policy_decisions = PolicyDecisionRecorder(
            self.tool_governance_store.record_policy_decision
        )
        self.memory = MemoryFacade(
            store,
            graph_store,
            policy_engine=self._policy_engine,
            policy_decisions=self._policy_decisions,
        )
        self.capture_service = capture_service
        self.artifact_service = ArtifactService(settings, prompts=self._prompts)
        self._structured_client = build_structured_model_client(
            settings.structured,
            settings.langsmith,
            prompts=self._prompts,
        )
        # Unified LLM ports: every application caller depends on these instead of
        # ``OpenAI`` / ``traced_chat_completion``. ``model_client`` serves
        # tool_calling + free-form text; ``structured_client`` serves every
        # JSON-schema / Pydantic structured-output call.
        from personal_agent.infra.structured_model import (
            build_chat_model_client,
        )

        self._model_client = build_chat_model_client(
            settings.openai,
            settings.langsmith,
            prompts=self._prompts,
        )
        if self._structured_client is not None:
            self.knowledge_service.relation_judge = LLMClaimRelationJudge(
                self._structured_client
            )
            self.knowledge_service.semantic_evidence_extractor = (
                LLMSemanticEvidenceExtractor(self._structured_client)
            )
            self.knowledge_service.semantic_claim_extractor = LLMSemanticClaimExtractor(
                self._structured_client
            )
            self.knowledge_service.claim_grounding_judge = LLMClaimGroundingJudge(
                self._structured_client
            )
        self._research_event_client = self._structured_client
        self._planner_client = self._structured_client
        self._tool_executor = ToolExecutor(
            prompts=self._prompts,
            audit_sink=self.tool_governance_store,
            policy_engine=self._policy_engine,
            policy_decisions=self._policy_decisions,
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
        self._llm = LlmClient(
            settings,
            model_client=self._model_client,
            prompts=self._prompts,
        )
        self._digest_formatter = DigestFormatter()
        self._review_digest_use_case = ReviewDigestUseCase(
            self.memory,
            formatter=self._digest_formatter,
            graph_store=self.graph_store,
        )
        self._knowledge_gap_use_case = KnowledgeGapUseCase(
            KnowledgeGapAnalyzer(
                self.memory,
                graph_store=self.graph_store,
                min_degree=settings.knowledge_gap.min_entity_degree,
                max_gaps=settings.knowledge_gap.max_gaps_per_run,
                recent_note_limit=settings.knowledge_gap.recent_note_limit,
                question_llm=self._rewrite_gap_question,
            )
        )
        self._knowledge_consolidation_use_case = KnowledgeConsolidationUseCase(
            self.memory, prompts=self._prompts,
            capture=lambda **kwargs: self.execute_capture(**kwargs),
            generate_draft=lambda prompt: self._llm.generate_answer(
                prompt,
                prompt_name="note_consolidation",
                prompt_version=self._prompts.get("knowledge.consolidation.draft").version,
            ),
        )
        self._research_service = ResearchService(
            self.research_store,
            self._tool_executor,
            prompts=self._prompts,
            generate_text=lambda prompt, name: self._llm.generate_answer(
                prompt,
                prompt_name=name,
                prompt_version=self._prompts.get(name).version,
            ),
            save_note=lambda **kwargs: self.execute_capture(**kwargs),
            event_extractor=StructuredResearchEventExtractor(
                settings.langextract,
                model_client=self._research_event_client,
            ),
            default_limits=ResearchLimits(
                max_queries=settings.research.max_queries,
                max_exploration_queries=settings.research.max_exploration_queries,
                max_verification_queries=settings.research.max_verification_queries,
                max_satisfaction_model_calls=settings.research.max_satisfaction_model_calls,
                max_search_results=settings.research.max_search_results,
                max_fulltext_fetches=settings.research.max_fulltext_fetches,
                max_tool_calls=settings.research.max_tool_calls,
            ),
        )
        self._tool_executor.register(
            build_create_research_subscription_tool(self._research_service)
        )
        self._tool_executor.register(
            build_research_prepare_run_tool(self._research_service)
        )
        self._tool_executor.register(
            build_research_initialize_state_tool(self._research_service)
        )
        self._tool_executor.register(
            build_research_run_loop_tool(self._research_service)
        )
        self._tool_executor.register(
            build_research_synthesize_digest_tool(self._research_service, prompts=self._prompts)
        )
        self._tool_executor.register(
            build_research_verify_digest_tool(self._research_service)
        )
        self._register_tools()
        conversation_root = self.settings.data_dir / "conversation_journal"
        conversation_journal = SqliteInteractionJournal(conversation_root)
        experiment_deployment = None
        experiment_completion = None
        bash_profile = None
        bash_authorization = None
        bash_execution = None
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
            from personal_agent.tools.bash import build_bash_tool

            bash_execution = NativeBashExecutionBackend(
                work_root=self.settings.data_dir / "bash_execution_jobs",
                profile=bash_profile, prompts=self._prompts,
            )
            bash_service = BashExecutionService(
                artifacts=self.artifact_service, journal=BashExecutionRecords(conversation_journal), execution=bash_execution,
                profile=bash_profile, prompts=self._prompts,
            )
            self._tool_executor.register(build_bash_tool(bash_service, prompts=self._prompts))
        self._bash_backend = bash_execution
        skill_catalog = None
        skill_scripts = None
        if settings.skill_root is not None or settings.skill_scopes.users or settings.skill_scopes.projects:
            from personal_agent.infra.skill_files import load_skill_catalog, read_skill_scripts
            from personal_agent.tools.load_skill import build_load_skill_tool

            skill_catalog = load_skill_catalog(settings.skill_root, settings.skill_scopes)
            if skill_catalog.available:
                self._tool_executor.register(build_load_skill_tool(skill_catalog, prompts=self._prompts))
                if bash_profile is not None:
                    from personal_agent.application.bash_execution.models import BASH_DEFAULT_INPUTS_DIR, BASH_SHARED_INPUTS_DIR
                    from personal_agent.application.conversation.skills import publish_skill_scripts

                    input_root = BASH_SHARED_INPUTS_DIR if bash_profile.workspace is not None else BASH_DEFAULT_INPUTS_DIR
                    skill_scripts = partial(publish_skill_scripts, input_root=input_root,
                                            read_scripts=read_skill_scripts, artifacts=self.artifact_service)
        from personal_agent.application.conversation.answer_results import DirectAnswerResult
        from personal_agent.application.conversation.goal_module import GoalModule
        from personal_agent.application.conversation.history_compaction import bind_history_context

        goal_module = GoalModule() if settings.conversation_goal_mode is ConversationGoalMode.ENABLED else None
        answer_result = DirectAnswerResult(self.settings.answer_result, feature_flags=self.settings.feature_flags)
        workspace_changes, mcp_tools = bind_workspace_changes(
            settings, mcp_tools, policy=self._policy_engine, decisions=self._policy_decisions,
            audit=self.tool_governance_store, journal=conversation_journal, prompts=self._prompts,
        )
        self._conversation_service = ConversationService(
            self._structured_client,
            prompts=self._prompts,
            policy_decisions=self._policy_decisions,
            tool_port=self._tool_executor,
            agent_port=self._agent_gateway,
            artifact_port=self.artifact_service,
            artifact_search=RipgrepArtifactSearch(prompts=self._prompts),
            knowledge_writer=self.knowledge_service,
            knowledge_reader=ConversationKnowledgeReadAdapter(self.knowledge_service),
            knowledge_lifecycle=self.knowledge_lifecycle_service,
            workspace_changes=workspace_changes,
            budget=ConversationBudget(
                LoopBudgetPolicy(**self.settings.interaction_loop.model_dump()),
                conversation_journal,
                bash_authorization,
            ),
            journal=conversation_journal,
            model_originals=FileModelInvocationOriginals(conversation_root),
            experiment_deployment=experiment_deployment,
            experiment_completion=experiment_completion,
            bash_authorization=bash_authorization,
            answer_result=answer_result,
            tool_profile=settings.conversation_tools,
            skill_catalog=skill_catalog,
            skill_scripts=skill_scripts,
            goal_module=goal_module,
            context_hooks_factory=partial(
                bind_history_context, journal=conversation_journal, artifacts=self.artifact_service,
                goal_module=goal_module, prompts=self._prompts,
            ) if self.artifact_service is not None and self._structured_client is not None else None,
            session_event_listeners=session_event_listeners,
            experiment_model_capacity_valid=all(
                config.capacity is not None
                and config.capacity.provider_host == urlparse(config.base_url or "").hostname
                and config.capacity.model == config.model
                for config in (self.settings.openai, self.settings.structured)
            ),
            verification_input_budget=(
                self.settings.structured.capacity.context_window_tokens - 32_768
                - self.settings.structured.capacity.protocol_reserve_tokens
                - len(json.dumps({"model": self.settings.structured.model,
                    "extra_body": self.settings.structured.extra_body}, ensure_ascii=True).encode("ascii"))
                if self.settings.structured.capacity is not None else None
            ),
            action_diagnostics_reveal_field_names=(
                self.settings.action_diagnostics_reveal_field_names
            ),
        )
        if self._structured_client is not None:
            self._tool_executor.register(build_verify_interaction_draft_tool(
                self._conversation_service.generate_verification,
                prompts=self._prompts,
            ))
        register_mcp_tools(self._tool_executor, mcp_tools)
        self._sync_procedure_definitions()
        self._procedure_runtime = ProcedureRuntime(
            ProcedureMaterializer(PROCEDURE_CATALOG),
        )
        self._verifier = create_answer_verifier(settings)
        self._step_projection_validator = StepProjectionValidator(
            tool_executor=self._tool_executor
        )

    def close(self) -> None:
        if self._bash_backend is not None:
            self._bash_backend.close_task_workspace()

    @property
    def agent_gateway(self) -> AgentGateway:
        return self._agent_gateway

    @property
    def review_digest_use_case(self) -> ReviewDigestUseCase:
        return self._review_digest_use_case

    @property
    def knowledge_gap_use_case(self) -> KnowledgeGapUseCase:
        return self._knowledge_gap_use_case

    @property
    def research_service(self) -> ResearchService:
        return self._research_service

    def create_research_subscription(
        self, subscription: ResearchSubscriptionRecord
    ) -> ResearchSubscriptionRecord:
        return self._research_service.create_subscription(subscription)

    def run_research_once(
        self,
        *,
        user_id: str,
        topic: str,
        instructions: str = "",
        max_items: int = 5,
        lookback_hours: int = 24,
        **_: object,
    ):
        """Execute the mandatory one-shot ResearchRun procedure.

        Decision Ownership Taxonomy: deterministic mandatory route.  The
        accepted HTTP command owns topic, instructions, limits, and user
        scope; the versioned Research procedure uniquely fixes the transaction
        order.  This code introduces no intent or replacement payload.
        """
        run = self._research_service.prepare_run(
            user_id=user_id,
            topic=topic,
            instructions=instructions,
            max_items=max_items,
            lookback_hours=lookback_hours,
        )
        try:
            return self._research_service.execute_run(run.id, max_items=max_items)
        except Exception:
            logger.exception("One-shot ResearchRun failed run_id=%s", run.id)
            return self.research_store.get_run(run.id) or run

    def enqueue_research_subscription(self, subscription_id: str):
        subscription = self.research_store.get_subscription(subscription_id)
        if subscription is None:
            return None
        return self._research_service.enqueue_subscription_run(
            subscription,
            trigger_type="manual",
        )

    def submit_research_feedback(self, feedback: ResearchFeedback):
        return self._research_service.feedback(feedback)

    def save_research_event(self, event_id: str, *, user_id: str):
        return self._research_service.save_event(event_id, user_id=user_id)

    def _sync_procedure_definitions(self) -> None:
        try:
            self.procedure_definition_store.sync_registry(PROCEDURE_CATALOG)
        except Exception:
            logger.exception("Failed to sync procedure definitions")

    # ---- tool registry (capture / search / delete tools) ----

    def _register_tools(self) -> None:
        if self.capture_service is not None:
            self._tool_executor.register(build_capture_url_tool(self.capture_service))
            self._tool_executor.register(build_web_read_tool(self.settings, self.capture_service, prompts=self._prompts))
            self._tool_executor.register(
                build_capture_upload_tool(self.capture_service, self.artifact_service)
            )
        self._tool_executor.register(build_write_artifact_tool(self.artifact_service, prompts=self._prompts))
        self._tool_executor.register(
            build_graph_search_tool(self._active_graph_store(), prompts=self._prompts)
        )
        self._tool_executor.register(
            build_capture_text_tool(
                lambda text, source_type="text", user_id="default": (
                    self.execute_capture(
                        text=text,
                        source_type=source_type,
                        user_id=user_id,
                    )
                )
            )
        )
        self._tool_executor.register(build_list_recent_notes_tool(self.memory))
        self._tool_executor.register(build_get_note_tool(self.memory, prompts=self._prompts))
        self._tool_executor.register(build_find_similar_notes_tool(self.memory))
        self._tool_executor.register(build_update_note_tool(self.memory))
        self._tool_executor.register(build_supersede_note_tool(self.memory))
        self._tool_executor.register(build_mark_note_deprecated_tool(self.memory))
        self._tool_executor.register(build_mark_notes_conflicted_tool(self.memory))
        self._tool_executor.register(
            build_consolidate_knowledge_tool(self._knowledge_consolidation_use_case, prompts=self._prompts)
        )
        self._tool_executor.register(
            build_review_digest_tool(self._review_digest_use_case)
        )
        self._tool_executor.register(
            build_inspect_knowledge_gaps_tool(self._knowledge_gap_use_case)
        )
        self._tool_executor.register(
            build_list_research_subscriptions_tool(self._research_service)
        )
        self._tool_executor.register(
            build_update_research_subscription_tool(self._research_service)
        )
        self._tool_executor.register(
            build_pause_research_subscription_tool(self._research_service)
        )
        self._tool_executor.register(
            build_resume_research_subscription_tool(self._research_service)
        )
        self._tool_executor.register(
            build_run_research_subscription_now_tool(self._research_service)
        )
        self._tool_executor.register(
            build_list_research_runs_tool(self._research_service)
        )
        self._tool_executor.register(
            build_get_research_digest_tool(self._research_service, prompts=self._prompts)
        )
        self._tool_executor.register(
            build_submit_research_feedback_tool(self._research_service)
        )
        self._tool_executor.register(
            build_save_research_event_tool(self._research_service)
        )
        self._tool_executor.register(build_inspect_worker_queue_tool(self))
        self._tool_executor.register(build_retry_worker_task_tool(self))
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

    def list_tools(self, *, include_internal: bool = False) -> list:
        if include_internal:
            return self._tool_executor.list_tools()
        return self._tool_executor.list_tools(
            exposures={"public_agent", "scoped_agent", "admin"}
        )

    def capability_inventory(self):
        return build_runtime_capability_inventory(
            tools=self._tool_executor.list_tools(),
            mcp_config=self.settings.mcp,
            agent_profiles=self._agent_gateway.profiles(),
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
        execution_scope: ExecutionScope, source_platform: EntrySource,
    ):
        self.authorize_entry(execution_scope.principal, source_platform)
        return self._tool_executor.invoke_direct(
            name,
            arguments,
            execution_scope=execution_scope,
            source_platform=source_platform,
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

    # ---- ingestion pipeline (capture → graph) ----

    def _ingestion(self) -> IngestionPipeline:
        """Build a pipeline bound to current settings/store/graph_store.

        Built per-call so test doubles that swap ``self.graph_store`` after
        construction (a common fixture pattern) take effect immediately.
        """
        return IngestionPipeline(
            settings=self.settings,
            memory=self.memory,
            graph_store=self._active_graph_store(),
            worker_queue=self.worker_queue_store,
        )

    def _active_graph_store(self):
        return self.graph_store

    def _bind_active_graph_store_to_memory(self) -> None:
        self.memory.graph = self._active_graph_store()

    def execute_capture(
        self,
        text: str,
        source_type: str = "text",
        user_id: str | None = None,
        source_ref: str | None = None,
        metadata: dict[str, str] | None = None,
    ) -> "CaptureResult":
        result = self._ingestion().ingest(
            text=text,
            source_type=source_type,
            user_id=user_id,
            source_ref=source_ref,
            metadata=metadata,
        )
        normalized_user = user_id or self.settings.default_user
        try:
            self.knowledge_service.ingest_text(
                text=text,
                source_type=source_type,
                user_id=normalized_user,
                owner_id=self._owner_id(normalized_user),
                source_ref=source_ref,
                raw_location=source_ref or "",
                created_by="user",
            )
        except Exception:
            logger.exception(
                "Knowledge projection write failed during capture user=%s",
                normalized_user,
            )
        return result

    def execute_consolidate(
        self,
        *,
        topic: str,
        user_id: str = "default",
    ) -> dict:
        return self._knowledge_consolidation_use_case.execute(
            topic=topic,
            user_id=user_id,
        ).model_dump(mode="json")

    def inspect_knowledge_gaps(self, user_id: str):
        return self.knowledge_service.plan_review_and_gaps(
            owner_id=self._owner_id(user_id),
            limit=self.settings.knowledge_gap.max_gaps_per_run,
        )

    def _owner_id(self, user_id: str | None) -> str:
        return AuthenticatedPrincipal(
            tenant_id="personal-agent",
            user_id=user_id or self.settings.default_user or "default",
        ).principal_id

    def _knowledge_capture_result(
        self,
        ingest: IngestKnowledgeResult,
        *,
        metadata: dict[str, str] | None = None,
    ) -> CaptureResult:
        artifact = ingest.artifact
        active_claims = [
            claim
            for claim in ingest.claims
            if claim.state in {"active", "verified", "grounded", "conflicted"}
        ]
        title = (
            ingest.knowledge_items[0].title
            if ingest.knowledge_items
            else (
                active_claims[0].statement[:48]
                if active_claims
                else "Knowledge artifact"
            )
        )
        summary = (
            ingest.knowledge_items[0].summary
            if ingest.knowledge_items
            else (active_claims[0].statement if active_claims else artifact.text[:240])
        )
        note = KnowledgeNote(
            id=ingest.knowledge_items[0].knowledge_item_id
            if ingest.knowledge_items
            else artifact.artifact_id,
            user_id=artifact.user_id,
            source=NoteSource(
                type=artifact.source_type,
                ref=artifact.source_ref,
                fingerprint=artifact.content_hash,
                metadata={
                    **(metadata or {}),
                    "owner_id": artifact.owner_id,
                    "artifact_id": artifact.artifact_id,
                    "extraction_run_id": ingest.extraction_run.extraction_run_id,
                    "claim_ids": [claim.claim_id for claim in ingest.claims],
                    "evidence_span_ids": [
                        span.evidence_span_id for span in ingest.evidence_spans
                    ],
                    "admission_results": [
                        decision.admission_result
                        for decision in ingest.admission_decisions
                    ],
                },
            ),
            body=NoteBody(
                title=title,
                content=artifact.text,
                summary=summary,
            ),
        )
        note.version.content_hash = artifact.content_hash
        note.version.source_fingerprint = artifact.content_hash
        note.version.chunking_version = "knowledge:evidence-block-v1"
        note.version.graph_extraction_version = "knowledge:claim-v1"
        chunk_notes = [
            KnowledgeNote(
                id=block.evidence_block_id,
                user_id=artifact.user_id,
                source=NoteSource(
                    type=f"{artifact.source_type}_chunk",
                    ref=artifact.source_ref,
                    fingerprint=artifact.content_hash,
                    metadata={
                        "owner_id": artifact.owner_id,
                        "artifact_id": artifact.artifact_id,
                        "evidence_block_id": block.evidence_block_id,
                    },
                ),
                body=NoteBody(
                    title=f"{title} · {block.locator}",
                    content=block.full_context,
                    summary=block.full_context[:240],
                ),
            )
            for block in ingest.evidence_blocks
            if len(ingest.evidence_blocks) > 1
        ]
        for chunk in chunk_notes:
            chunk.version.content_hash = artifact.content_hash
            chunk.version.source_fingerprint = artifact.content_hash
            chunk.version.chunking_version = "knowledge:evidence-block-v1"
            chunk.version.graph_extraction_version = "knowledge:claim-v1"
        review_card = None
        if active_claims:
            review_card = ReviewCard(
                note_id=note.id,
                prompt=f"复习：{active_claims[0].statement}",
                answer_hint=active_claims[0].statement,
            )
        return CaptureResult(
            note=note,
            chunk_notes=chunk_notes,
            related_notes=[],
            review_card=review_card,
        )

    def _rewrite_gap_question(self, gap) -> str | None:
        if not self.settings.openai.api_key or not self.settings.openai.base_url:
            return None
        prompt = (
            self._prompts.render('knowledge.gap_question', gap_type=gap.gap_type, entities=', '.join(gap.entities) or self._prompts.render('knowledge.gap_no_entities'), question=gap.question)
        )
        return self._llm.generate_answer(prompt, prompt_name="knowledge_gap_question", prompt_version=self._prompts.get("knowledge.gap_question").version)

    def sync_note_to_graph(self, note_id: str) -> bool:
        return self._ingestion().sync_note_to_graph(note_id)

    def enqueue_graph_sync(
        self, note_id: str, *, user_id: str | None = None
    ) -> str | None:
        note = self.memory.get_note(note_id)
        if note is None:
            return None
        if user_id is not None and note.user_id != user_id:
            return None
        task = self.worker_queue_store.enqueue(
            queue="graph",
            task_type="graph_sync_note",
            payload={
                "note_id": note.id,
                "user_id": note.user_id,
                "title": note.body.title,
            },
            idempotency_key=f"graph_sync_note:{note.id}",
            max_attempts=1,
        )
        return task.task_id

    def drain_worker_queue(
        self,
        queue: str = "graph",
        *,
        limit: int = 10,
        worker_id: str = "runtime-worker",
    ) -> dict[str, int]:
        """Synchronously drain queued worker tasks.

        This is the Phase 3 bridge before a separate worker process exists.
        It exercises the same durable queue/lease/complete/fail path that a
        future background worker will use.
        """
        from personal_agent.orchestration.worker import WorkflowWorker

        worker = WorkflowWorker(
            self,
            queue=queue,
            worker_id=worker_id,
            max_running_per_user=1,
        )
        total = {"leased": 0, "completed": 0, "failed": 0, "unsupported": 0}
        for _ in range(max(0, limit)):
            current = worker.run_once()
            for key in total:
                total[key] += getattr(current, key)
            if current.leased == 0:
                break
        return total

    def worker_queue_stats(self, queue: str | None = None) -> dict[str, int]:
        return self.worker_queue_store.queue_stats(queue)

    def retry_dead_worker_task(self, task_id: str) -> bool:
        return self.worker_queue_store.retry_dead(task_id)

    def sync_notes_to_graph(self, note_ids: list[str]) -> dict[str, bool]:
        return self._ingestion().sync_notes_to_graph(note_ids)

    def reconcile_graph_sync(
        self,
        user_id: str,
        *,
        graph_episode_uuids: list[str] | None = None,
        retry_statuses: list[str] | None = None,
        clean_orphans: bool = False,
    ):
        self._bind_active_graph_store_to_memory()
        return self.memory.reconcile_graph_sync(
            user_id,
            graph_episode_uuids=graph_episode_uuids,
            retry_statuses=retry_statuses,
            clean_orphans=clean_orphans,
            sync_note=self.sync_note_to_graph,
        )

    # ---- public properties (delegate to private fields so test mocks are visible) ----

    @property
    def tool_executor(self):
        return self._tool_executor

    @property
    def procedure_runtime(self):
        return self._procedure_runtime

    @property
    def step_projection_validator(self):
        return self._step_projection_validator

    def authorize_entry(
        self, principal: AuthenticatedPrincipal, source_platform: EntrySource, *, preflight: bool = False
    ) -> None:
        decision = self._policy_engine.evaluate(PolicyInput(
            action="entry_access", principal=principal, source_platform=source_platform,
            execution_mode="entry", permission_scope="agent:entry",
        ))
        if not preflight or not decision.allowed:
            self._policy_decisions.record(PolicyDecisionEvent(
                action="entry_access", effect=decision.effect, rule=decision.rule,
                reason=decision.reason, user_id=principal.principal_id,
                source_platform=source_platform, permission_scope="agent:entry", execution_mode="entry",
            ))
        if not decision.allowed:
            raise EntryPolicyDenied(decision.reason)

    def converse(self, *, principal: AuthenticatedPrincipal, source_platform: EntrySource, **kwargs):
        self.authorize_entry(principal, source_platform)
        return self._conversation_service.respond(principal=principal, source_platform=source_platform, **kwargs)

    def add_session_event_listener(self, listener: ConversationEventListener) -> None:
        """Attach an observer during host assembly, before serving requests."""
        self._conversation_service.add_session_event_listener(listener)

    def add_loop_feedback_provider(self, provider: LoopFeedbackProvider) -> None:
        self._conversation_service.add_loop_feedback_provider(provider)

    def conversation_trace(self, turn_id: str, *, principal):
        return self._conversation_service.trace(
            turn_id,
            principal=principal,
        )

    def steer_conversation_turn(self, turn_id: str, *, principal: AuthenticatedPrincipal, request):
        self.authorize_entry(principal, "web")
        return self._conversation_service.steer_turn(turn_id, principal=principal, request=request)

    def decide_conversation_knowledge_save(self, **kwargs):
        return self._conversation_service.decide_knowledge_save(**kwargs)

    def decide_workspace_changes(self, *, principal: AuthenticatedPrincipal, **kwargs):
        self.authorize_entry(principal, "web")
        return self._conversation_service.decide_workspace_changes(principal=principal, **kwargs)

    def list_procedure_definitions(self):
        return self.procedure_definition_store.list_definitions()

    def set_procedure_deployment(self, procedure_id: str, **kwargs):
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

        spec = (
            ProcedureDefinition.from_definition_payload(spec_payload)
            if spec_payload is not None
            else self.procedure_definition_store.select_active_spec(
                procedure_id,
                registry=PROCEDURE_CATALOG,
                routing_key=routing_key,
            )
        )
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

    def execute_digest(self, user_id: str | None = None) -> DigestResult:
        normalized_user = user_id or self.settings.default_user
        logger.info("Generating digest user=%s", normalized_user)
        digest = self._review_digest_use_case.generate(normalized_user)
        return DigestResult(
            message=self._digest_formatter.to_text(digest),
            recent_notes=digest.recent_notes,
            due_reviews=digest.due_cards,
        )

    # ---- admin / maintenance (formerly RuntimeAdminMixin) ----

    def health(self) -> dict[str, object]:
        graph_status = self.graph_store.status()
        return {
            "status": "ok",
            "graphiti": graph_status,
        }

    def reset_debug_data(self) -> ResetResult:
        logger.warning("Resetting all development data stores")
        protected_eval_groups = _protected_eval_graph_group_ids(
            self.settings,
            graph_store=self.graph_store,
        )
        deleted_graph_nodes = self.graph_store.clear_all_data(
            preserve_group_ids=protected_eval_groups
        )
        self.memory.ensure_schema()
        counts = PostgresDebugResetStore(self.settings.postgres_url).clear_all_data()
        deleted_upload_files = clear_upload_files(self.settings.data_dir)
        return ResetResult(
            deleted_notes=counts["notes"],
            deleted_reviews=counts["reviews"],
            deleted_upload_files=deleted_upload_files,
            deleted_graph_nodes=deleted_graph_nodes,
            deleted_checkpoints=counts["checkpoints"],
            deleted_checkpoint_blobs=counts["checkpoint_blobs"],
            deleted_checkpoint_writes=counts["checkpoint_writes"],
            deleted_checkpoint_migrations=counts["checkpoint_migrations"],
            truncated_postgres_tables=counts["postgres_tables"],
            deleted_postgres_rows=counts["postgres_rows"],
        )

    # ---- short aliases ----

    def digest(self, user_id: str | None = None) -> DigestResult:
        return self.execute_digest(user_id=user_id)


__all__ = [
    "AgentRuntime",
    "CaptureResult",
    "DigestResult",
    "ResetResult",
]
