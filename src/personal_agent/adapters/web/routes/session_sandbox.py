"""Authenticated Web control for a session's sandbox mode."""

from contextlib import contextmanager

from fastapi import FastAPI, HTTPException, Request, Response

from personal_agent.application.conversation.errors import ConversationOperationNotFound
from personal_agent.application.workspace.sandbox import (
    SandboxBusy, SandboxModeChange, SandboxModeUnavailable, SandboxModeView, SandboxRevisionConflict,
)
from personal_agent.kernel.contracts.policy import EntryPolicyDenied
from personal_agent.orchestration.service import AgentService

from ._shared import resolve_principal
from .conversation import WebSessionId


@contextmanager
def _sandbox_mode_response():
    try:
        yield
    except ConversationOperationNotFound:
        raise HTTPException(status_code=404, detail="Resource not found.") from None
    except EntryPolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except SandboxRevisionConflict as exc:
        raise HTTPException(status_code=409, detail={
            "code": "sandbox_mode_conflict",
            "message": "会话沙箱模式已更新。请查看当前模式后重新提交。",
            "current": exc.current.model_dump(mode="json"),
        }) from exc
    except SandboxBusy as exc:
        raise HTTPException(status_code=409, detail={
            "code": "sandbox_mode_busy", "message": "沙箱正在使用。请在操作结束后重试。",
        }) from exc
    except SandboxModeUnavailable as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def register_session_sandbox_routes(app: FastAPI, *, service: AgentService) -> None:
    path = "/api/conversation/sessions/{session_id}/sandbox-mode"

    @app.get(path, response_model=SandboxModeView)
    def read_sandbox_mode(session_id: WebSessionId, request: Request) -> SandboxModeView:
        with _sandbox_mode_response():
            return service.session_sandbox_mode(session_id, principal=resolve_principal(request))

    @app.put(path, response_model=SandboxModeView)
    def select_sandbox_mode(session_id: WebSessionId, body: SandboxModeChange, request: Request) -> SandboxModeView:
        with _sandbox_mode_response():
            return service.session_sandbox_mode(session_id, principal=resolve_principal(request), change=body)

    @app.delete("/api/conversation/sessions/{session_id}/workspace", status_code=204)
    def close_workspace(session_id: WebSessionId, request: Request) -> Response:
        with _sandbox_mode_response():
            service.close_task_workspace(session_id, principal=resolve_principal(request))
            return Response(status_code=204)
