"""Authenticated session model selection over HTTP."""

from contextlib import contextmanager

from fastapi import FastAPI, HTTPException, Request

from personal_agent.application.conversation.errors import ConversationOperationNotFound
from personal_agent.application.conversation.session_model import (
    SessionModelConflict,
    SessionModels,
    SessionModelUnavailable,
    SessionModelUpdate,
    SessionModelView,
)
from personal_agent.kernel.contracts.policy import EntryPolicyDenied
from personal_agent.kernel.contracts.scope import SessionId

from ._shared import resolve_principal


@contextmanager
def _session_model_response():
    try:
        yield
    except ConversationOperationNotFound:
        raise HTTPException(status_code=404, detail="Resource not found.") from None
    except EntryPolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except SessionModelConflict as exc:
        raise HTTPException(status_code=409, detail={
            "code": "session_model_conflict",
            "message": "本会话的模型选择已更新。请查看当前选择后重新提交。",
            "current": exc.current.model_dump(mode="json"),
        }) from exc
    except SessionModelUnavailable as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def register_session_model_routes(app: FastAPI, *, selection: SessionModels) -> None:
    path = "/api/conversation/sessions/{session_id}/model"

    @app.get(path, response_model=SessionModelView)
    def read_session_model(session_id: SessionId, request: Request) -> SessionModelView:
        with _session_model_response():
            return selection.read(resolve_principal(request), session_id)

    @app.put(path, response_model=SessionModelView)
    def select_session_model(session_id: SessionId, body: SessionModelUpdate, request: Request) -> SessionModelView:
        with _session_model_response():
            return selection.select(resolve_principal(request), session_id, body)
