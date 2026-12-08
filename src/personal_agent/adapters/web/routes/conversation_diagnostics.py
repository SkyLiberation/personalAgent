"""HTTP projection of authorized conversation diagnostics."""

from contextlib import contextmanager
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request, Response
from pydantic import Field

from personal_agent.application.conversation.errors import ConversationOperationConflict, ConversationOperationNotFound
from personal_agent.application.conversation.observation.invocation_history import InvocationHistoryView
from personal_agent.application.conversation.observation.diagnostics import ConversationDiagnostics
from personal_agent.application.conversation.observation.runtime_metrics import SessionMetricsView, TurnMetricsView
from personal_agent.kernel.contracts.policy import EntryPolicyDenied
from personal_agent.kernel.contracts.scope import SessionId, TurnId

from ._shared import is_admin, resolve_principal


@contextmanager
def _authorized_query():
    try:
        yield
    except EntryPolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (ConversationOperationNotFound, PermissionError):
        raise HTTPException(status_code=404, detail="Resource not found.") from None


def register_conversation_diagnostics(app: FastAPI, *, diagnostics: ConversationDiagnostics) -> None:
    @app.get("/api/conversation/turns/{turn_id}/metrics", response_model=TurnMetricsView)
    def turn_metrics(turn_id: TurnId, request: Request, step: Annotated[int | None, Query(ge=1)] = None,
                     revision: Annotated[int | None, Query(ge=1)] = None):
        if set(request.query_params) - {"step", "revision"} or any(
            len(request.query_params.getlist(key)) > 1 for key in ("step", "revision")
        ):
            raise HTTPException(status_code=422, detail="此查询只接受单个 step 和 revision 参数。")
        with _authorized_query():
            return diagnostics.turn_metrics(
                turn_id, step_no=step, revision=revision, principal=resolve_principal(request), include_audit=is_admin(request),
            )

    @app.get("/api/conversation/turns/{turn_id}/invocations/{invocation_id}/history",
             response_model=InvocationHistoryView)
    def invocation_history(turn_id: TurnId, invocation_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")],
                           request: Request, node: Annotated[str | None, Query(pattern=r"^[0-9a-f]{64}$")] = None,
                           search: Annotated[str | None, Query(min_length=1, max_length=256)] = None):
        if not is_admin(request):
            raise HTTPException(status_code=403, detail="当前身份无权读取调用历史正文。")
        with _authorized_query():
            return diagnostics.invocation_history(turn_id, invocation_id, principal=resolve_principal(request),
                                                  node=node, search=search)

    @app.get("/api/conversation/turns/{turn_id}/invocations/{invocation_id}/attempts/{attempt_id}/request",
             response_class=Response, responses={200: {"content": {"application/json": {}}}})
    def attempt_request(turn_id: TurnId, invocation_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")],
                        attempt_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")], request: Request) -> Response:
        if not is_admin(request):
            raise HTTPException(status_code=403, detail="当前身份无权读取模型实发请求正文。")
        with _authorized_query():
            try:
                raw = diagnostics.attempt_request(turn_id, invocation_id, attempt_id, principal=resolve_principal(request))
            except ConversationOperationConflict as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
        return Response(raw, media_type="application/json", headers={"Cache-Control": "no-store"})

    @app.get("/api/conversation/sessions/{session_id}/metrics", response_model=SessionMetricsView)
    def session_metrics(session_id: SessionId, request: Request) -> SessionMetricsView:
        if request.query_params:
            raise HTTPException(status_code=422, detail="会话指标覆盖整段会话。")
        with _authorized_query():
            return diagnostics.session_metrics(session_id, principal=resolve_principal(request), include_audit=is_admin(request))
