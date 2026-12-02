from __future__ import annotations

from contextlib import ExitStack
from typing import TYPE_CHECKING

from personal_agent.application.conversation.models import ConversationHistoryTurn, ConversationSessionSummary
from personal_agent.application.conversation.runtime_metrics import SessionMetricsView, TurnMetricsView
from personal_agent.application.conversation.session_goal import SessionGoalView
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.policy import EntrySource
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, SessionId
from personal_agent.kernel.prompts import create_prompt_catalog
from personal_agent.orchestration.mcp_bindings import bind_mcp_tools
from personal_agent.orchestration.runtime import AgentRuntime

if TYPE_CHECKING:
    from personal_agent.application.conversation.skills import SkillCatalog


class AgentService:
    """Application service facade that owns the concrete runtime.

    ``AgentService`` is the boundary used by CLI, Web and Feishu adapters. It
    wires durable stores, then delegates use cases to an explicit
    ``AgentRuntime`` instance instead of inheriting runtime internals.
    """

    def __init__(
        self, settings: Settings | None = None,
        *, skill_catalog: "SkillCatalog | None" = None, host_web_goals: bool = False,
    ) -> None:
        resolved_settings = settings or Settings.from_env()
        prompts = create_prompt_catalog(resolved_settings.prompt_language)
        if not resolved_settings.postgres_url:
            raise ValueError("PERSONAL_AGENT_POSTGRES_URL is required for business persistence.")
        with ExitStack() as resources:
            mcp_sources = bind_mcp_tools(resolved_settings.mcp, resources)
            self.runtime = AgentRuntime(
                settings=resolved_settings,
                prompts=prompts,
                mcp_sources=mcp_sources,
                skill_catalog=skill_catalog,
                host_web_goals=host_web_goals,
            )

            resources.callback(self.runtime.close)
            self._resources = resources.pop_all()

    def startup(self) -> None:
        self.runtime.startup()

    def close(self) -> None:
        self._resources.close()

    def __enter__(self) -> AgentService:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

    @property
    def settings(self):
        return self.runtime.settings

    @settings.setter
    def settings(self, value):
        self.runtime.settings = value

    @property
    def tool_governance_store(self):
        return self.runtime.tool_governance_store

    @property
    def tool_executor(self):
        return self.runtime.tool_executor

    @property
    def agent_gateway(self):
        return self.runtime.agent_gateway

    @property
    def artifact_service(self):
        return self.runtime.artifact_service

    def health(self):
        return self.runtime.health()

    def list_tools(self, *, include_internal: bool = False):
        return self.runtime.list_tools(include_internal=include_internal)

    def capability_inventory(self):
        return self.runtime.capability_inventory()

    def execute_tool(
        self, name: str, arguments: dict[str, object], *,
        execution_scope: ExecutionScope, source_platform: EntrySource, admin_tool_access: bool = False,
    ):
        return self.runtime.execute_tool(
            name,
            arguments,
            execution_scope=execution_scope,
            source_platform=source_platform,
            admin_tool_access=admin_tool_access,
        )

    def query_tool_audit(self, **filters):
        return self.runtime.query_tool_audit(**filters)

    def query_policy_decisions(self, **filters):
        return self.runtime.query_policy_decisions(**filters)

    def trace_tool_call(self, idempotency_key: str, *, reveal: bool = False):
        return self.runtime.trace_tool_call(idempotency_key, reveal=reveal)

    def audit_metrics(self, *, window_hours: int = 24):
        return self.runtime.audit_metrics(window_hours=window_hours)

    def converse(self, *args, **kwargs):
        return self.runtime.converse(*args, **kwargs)

    def authorize_entry(
        self, principal: AuthenticatedPrincipal, source_platform: EntrySource, *, preflight: bool = False
    ) -> None:
        self.runtime.authorize_entry(principal, source_platform, preflight=preflight)

    def conversation_trace(self, *args, **kwargs):
        return self.runtime.conversation_trace(*args, **kwargs)

    def conversation_metrics(self, turn_id: str, *, step_no: int | None, principal: AuthenticatedPrincipal,
                             include_audit: bool) -> TurnMetricsView:
        return self.runtime.conversation_metrics(turn_id, step_no=step_no, principal=principal, include_audit=include_audit)

    def list_conversation_sessions(
        self, *, principal: AuthenticatedPrincipal,
    ) -> tuple[ConversationSessionSummary, ...]:
        return self.runtime.list_conversation_sessions(principal=principal)

    def conversation_session_metrics(self, session_id: SessionId, *, principal: AuthenticatedPrincipal,
                                     include_audit: bool) -> SessionMetricsView:
        return self.runtime.conversation_session_metrics(session_id, principal=principal, include_audit=include_audit)

    def conversation_session_history(
        self, session_id: SessionId, *, principal: AuthenticatedPrincipal,
    ) -> tuple[ConversationHistoryTurn, ...]:
        return self.runtime.conversation_session_history(session_id, principal=principal)

    def session_goal(self, session_id: SessionId, *, principal: AuthenticatedPrincipal, command: str | None = None) -> SessionGoalView:
        return self.runtime.session_goal(session_id, principal=principal, command=command)

    def steer_conversation_turn(self, *args, **kwargs):
        return self.runtime.steer_conversation_turn(*args, **kwargs)

    def decide_workspace_changes(self, **kwargs):
        return self.runtime.decide_workspace_changes(**kwargs)

    def list_procedure_definitions(self):
        return self.runtime.list_procedure_definitions()

    def set_procedure_deployment(self, procedure_id: str, **kwargs):
        return self.runtime.set_procedure_deployment(procedure_id, **kwargs)

    def get_procedure_deployment(self, procedure_id: str, environment: str = "default"):
        return self.runtime.get_procedure_deployment(procedure_id, environment=environment)

    def record_procedure_eval_run(self, procedure_id: str, version: str, **kwargs):
        return self.runtime.record_procedure_eval_run(procedure_id, version, **kwargs)

    def get_procedure_eval_gate_status(self, procedure_id: str, version: str, **kwargs):
        return self.runtime.get_procedure_eval_gate_status(procedure_id, version, **kwargs)

    def set_procedure_eval_policy(self, procedure_id: str, **kwargs):
        return self.runtime.set_procedure_eval_policy(procedure_id, **kwargs)

    def evaluate_procedure_deployment_gate(self, procedure_id: str, version: str, **kwargs):
        return self.runtime.evaluate_procedure_deployment_gate(
            procedure_id,
            version,
            **kwargs,
        )

    def dry_run_procedure(self, **kwargs):
        return self.runtime.dry_run_procedure(**kwargs)

    def list_execution_artifacts(self, run_id: str, **kwargs):
        return self.runtime.list_execution_artifacts(run_id, **kwargs)

    def get_execution_artifact(self, artifact_id: str):
        return self.runtime.get_execution_artifact(artifact_id)

    def redact_execution_artifact(self, artifact_id: str, **kwargs):
        return self.runtime.redact_execution_artifact(artifact_id, **kwargs)

    def purge_expired_execution_artifacts(self, **kwargs):
        return self.runtime.purge_expired_execution_artifacts(**kwargs)

    def rebuild_execution_projection(self, run_id: str):
        return self.runtime.rebuild_execution_projection(run_id)

    def list_replay_runs(self, run_id: str, limit: int = 50):
        return self.runtime.list_replay_runs(run_id, limit=limit)

    def build_execution_debug_bundle(self, run_id: str):
        return self.runtime.build_execution_debug_bundle(run_id)
