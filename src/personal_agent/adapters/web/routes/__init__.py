"""FastAPI route modules."""

from __future__ import annotations

from fastapi import FastAPI

from personal_agent.adapters.web.context import WebAppContext
from personal_agent.adapters.web.routes.audit import register_audit_routes
from personal_agent.adapters.web.routes.artifacts import register_artifact_routes
from .conversation_trace import register_trace_route
from .sessions import register_sessions_routes
from .session_inputs import register_session_inputs_routes
from .session_turns import register_session_turns_routes
from .session_observation import register_session_observation_routes
from personal_agent.adapters.web.routes.conversation_diagnostics import register_conversation_diagnostics
from personal_agent.adapters.web.routes.session_goal import register_session_goal_routes
from personal_agent.adapters.web.routes.session_models import register_session_model_routes
from personal_agent.adapters.web.routes.session_sandbox import register_session_sandbox_routes
from personal_agent.adapters.web.routes.system import register_system_routes


def register_api_routes(app: FastAPI, context: WebAppContext) -> None:
    settings = context.settings
    register_artifact_routes(app, settings=settings, artifact_service=context.service.artifact_service)
    register_system_routes(app, service=context.service)
    register_audit_routes(app, service=context.service)
    controller = context.service.session_controller
    if controller is None:
        raise RuntimeError("Web 宿主缺少 api-session-controller 插件")
    register_sessions_routes(app, controller)
    register_session_inputs_routes(app, controller)
    register_session_turns_routes(app, controller)
    register_session_observation_routes(app, controller)
    register_trace_route(app, context.service)
    if context.service.session_goal_enabled:
        register_session_goal_routes(app, service=context.service)
    register_conversation_diagnostics(app, diagnostics=context.service.diagnostics)
    register_session_model_routes(app, selection=context.service.session_models)
    register_session_sandbox_routes(app, service=context.service)
