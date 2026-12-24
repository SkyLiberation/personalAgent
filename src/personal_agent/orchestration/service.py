from __future__ import annotations

from typing import TYPE_CHECKING

from personal_agent.application.conversation.session_goal import SessionGoalView
from personal_agent.application.workspace.sandbox import (
    SandboxModeChange,
    SandboxModeView,
)
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.policy import EntrySource
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
    SessionId,
)
from personal_agent.orchestration.runtime import AgentRuntime

if TYPE_CHECKING:
    from personal_agent.application.conversation.skills import WebAccount


class AgentService:
    """Application service facade that owns the concrete runtime.

    ``AgentService`` is the boundary used by CLI, Web and Feishu adapters. It
    delegates composition and use cases to a single owned ``AgentRuntime``.
    """

    def __init__(
        self, settings: Settings | None = None,
        *, web_account: "WebAccount | None" = None, host_web_sessions: bool = False,
    ) -> None:
        self.runtime = AgentRuntime(
            settings=settings or Settings.from_env(),
            web_account=web_account, host_web_sessions=host_web_sessions,
        )
        self.diagnostics = self.runtime.diagnostics
        self.session_models = self.runtime.session_models
        self.session_controller = self.runtime.session_controller
        self.create_cli_session = self.runtime.create_cli_session
        self.converse = self.runtime.converse

    def startup(self) -> None:
        self.runtime.startup()

    def close(self) -> None:
        self.runtime.close()

    def __enter__(self) -> AgentService:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

    @property
    def settings(self) -> Settings:
        return self.runtime.settings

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

    def authorize_entry(
        self, principal: AuthenticatedPrincipal, source_platform: EntrySource, *, preflight: bool = False
    ) -> None:
        self.runtime.authorize_entry(principal, source_platform, preflight=preflight)

    def conversation_trace(self, *args, **kwargs):
        return self.runtime.conversation_trace(*args, **kwargs)

    @property
    def session_goal_enabled(self) -> bool:
        return self.runtime.session_goal_enabled

    def session_goal(self, session_id: SessionId, *, principal: AuthenticatedPrincipal, command: str | None = None) -> SessionGoalView:
        return self.runtime.session_goal(session_id, principal=principal, command=command)

    def session_sandbox_mode(
        self, session_id: SessionId, *, principal: AuthenticatedPrincipal, change: SandboxModeChange | None = None,
    ) -> SandboxModeView:
        return self.runtime.session_sandbox_mode(session_id, principal=principal, change=change)

    def close_task_workspace(self, session_id: SessionId, *, principal: AuthenticatedPrincipal) -> None:
        self.runtime.close_task_workspace(session_id, principal=principal)
