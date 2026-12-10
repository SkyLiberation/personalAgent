from __future__ import annotations

from contextlib import ExitStack
from typing import TYPE_CHECKING

from personal_agent.application.conversation.models import ConversationSessionSummary, ConversationTurnView
from personal_agent.application.conversation.observation.session_observation import ObservedTurn
from personal_agent.application.conversation.session_goal import SessionGoalView
from personal_agent.application.workspace.sandbox import SandboxModeChange, SandboxModeView
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.policy import EntrySource
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, SessionId, TurnId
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
        *, skill_catalog: "SkillCatalog | None" = None, host_web_sessions: bool = False,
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
                host_web_sessions=host_web_sessions,
            )
            self.diagnostics = self.runtime.diagnostics
            self.session_models = self.runtime.session_models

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

    def list_conversation_sessions(
        self, *, principal: AuthenticatedPrincipal,
    ) -> tuple[ConversationSessionSummary, ...]:
        return self.runtime.list_conversation_sessions(principal=principal)

    def conversation_session_history(
        self, session_id: SessionId, *, principal: AuthenticatedPrincipal,
    ) -> tuple[ObservedTurn, ...]:
        return self.runtime.conversation_session_history(session_id, principal=principal)

    @property
    def session_goal_enabled(self) -> bool:
        return self.runtime.session_goal_enabled

    def session_goal(self, session_id: SessionId, *, principal: AuthenticatedPrincipal, command: str | None = None) -> SessionGoalView:
        return self.runtime.session_goal(session_id, principal=principal, command=command)

    def answer_plan_review(self, **kwargs):
        return self.runtime.answer_plan_review(**kwargs)

    def answer_question(self, **kwargs):
        return self.runtime.answer_question(**kwargs)

    def set_plan_mode(self, *args, **kwargs):
        return self.runtime.set_plan_mode(*args, **kwargs)

    def submit_session_input(self, *args, **kwargs):
        return self.runtime.submit_session_input(*args, **kwargs)

    def stop_web_turn(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                      turn_id: TurnId) -> ConversationTurnView:
        return self.runtime.stop_web_turn(principal, session_id, turn_id)

    def session_inputs(self, *args, **kwargs):
        return self.runtime.session_inputs(*args, **kwargs)

    def session_input(self, *args, **kwargs):
        return self.runtime.session_input(*args, **kwargs)

    def withdraw_session_input(self, *args, **kwargs):
        return self.runtime.withdraw_session_input(*args, **kwargs)

    def observe_session(self, *args, **kwargs):
        return self.runtime.observe_session(*args, **kwargs)

    async def wait_session(self, principal: AuthenticatedPrincipal, session_id: SessionId):
        return await self.runtime.wait_session(principal, session_id)

    def read_task_outcome(self, *args, **kwargs):
        return self.runtime.read_task_outcome(*args, **kwargs)

    def subscribe_session(self, *args, **kwargs):
        return self.runtime.subscribe_session(*args, **kwargs)

    def decide_approval(self, **kwargs):
        return self.runtime.decide_approval(**kwargs)

    def session_sandbox_mode(
        self, session_id: SessionId, *, principal: AuthenticatedPrincipal, change: SandboxModeChange | None = None,
    ) -> SandboxModeView:
        return self.runtime.session_sandbox_mode(session_id, principal=principal, change=change)

    def close_task_workspace(self, session_id: SessionId, *, principal: AuthenticatedPrincipal) -> None:
        self.runtime.close_task_workspace(session_id, principal=principal)
