from __future__ import annotations

from personal_agent.infra.artifact_ripgrep import RipgrepArtifactSearch

from functools import partial
import json
import logging
from typing import TYPE_CHECKING

from urllib.parse import urlparse

from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.policy import EntryPolicyDenied, EntrySource, PolicyDecisionEvent, PolicyInput
from personal_agent.kernel.contracts.goal import ConversationGoalMode
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, SessionId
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
    build_verify_interaction_draft_tool,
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
from personal_agent.application.conversation.local_tools import conversation_tool_definitions
from personal_agent.application.conversation.model_history import LoopFeedbackProvider
from personal_agent.application.conversation.models import ConversationHistoryTurn, ConversationSessionSummary
from personal_agent.orchestration.capability_inventory import (
    build_runtime_capability_inventory,
)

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
        from personal_agent.application.conversation.goal_module import GoalModule
        from personal_agent.application.conversation.history_compaction import bind_history_context

        goal_module = GoalModule() if settings.conversation_goal_mode is ConversationGoalMode.ENABLED else None
        answer_result = DirectAnswerResult(self.settings.answer_result, feature_flags=self.settings.feature_flags)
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
        self._conversation_service = ConversationService(
            self._structured_client,
            prompts=self._prompts,
            policy_decisions=self._policy_decisions,
            tool_port=self._tool_executor,
            agent_port=self._agent_gateway,
            artifact_port=self.artifact_service,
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
        for source in mcp_sources:
            self._tool_executor.register_source(source)
        self._mcp_sources = mcp_sources
        self._sync_procedure_definitions()
        self._step_projection_validator = StepProjectionValidator(
            tool_executor=self._tool_executor
        )

    def close(self) -> None:
        self._tool_executor.close()
        if self._close_workspace_tools is not None:
            self._close_workspace_tools()
        if self._bash_backend is not None:
            self._bash_backend.close_task_workspace()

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
        return build_runtime_capability_inventory(
            tools=snapshot.adapters,
            definitions=snapshot.definitions,
            mcp_config=self.settings.mcp,
            mcp_sources=(source.status() for source in self._mcp_sources),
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

    def list_conversation_sessions(
        self, *, principal: AuthenticatedPrincipal,
    ) -> tuple[ConversationSessionSummary, ...]:
        self.authorize_entry(principal, "web", preflight=True)
        return self._conversation_service.list_sessions(principal=principal)

    def conversation_session_history(
        self, session_id: SessionId, *, principal: AuthenticatedPrincipal,
    ) -> tuple[ConversationHistoryTurn, ...]:
        self.authorize_entry(principal, "web", preflight=True)
        return self._conversation_service.session_history(session_id, principal=principal)

    def steer_conversation_turn(self, turn_id: str, *, principal: AuthenticatedPrincipal, request):
        self.authorize_entry(principal, "web")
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
