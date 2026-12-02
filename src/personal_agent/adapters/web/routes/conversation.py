from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from personal_agent.application.conversation import (
    ConversationMessage,
    ConversationInteractionMode,
    ConversationFailure,
    ConversationInputError,
    ConversationOperationConflict,
    ConversationOperationNotFound,
    ConversationTurnView,
    ConversationWorkingPlan,
)
from personal_agent.application.conversation.errors import ConversationTurnBlocked, ConversationTurnPending
from personal_agent.application.conversation.runtime_metrics import SessionMetricsView, TurnMetricsView
from personal_agent.application.conversation.session_goal import GoalRoundSource, SessionGoalError, SessionGoalView, is_goal_command
from personal_agent.application.conversation.service import submitted_turn_id
from personal_agent.adapters.web.routes.entry_serializers import chunk_answer, sse_event
from personal_agent.application.conversation.models import (
    ConversationSessionSummary,
    ConversationTurnDisposition,
    InteractionTrace,
    TurnSteeringRequest,
)
from personal_agent.application.conversation.workspace_changes import (
    Decision as WorkspaceDecision, Digest as WorkspaceDigest, WorkspaceChangeConfirmation, WorkspaceChangeReceipt,
)
from personal_agent.orchestration.service import AgentService
from personal_agent.kernel.contracts.policy import EntryPolicyDenied
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId, TurnId
from personal_agent.adapters.web.routes._shared import is_admin, resolve_principal
from personal_agent.adapters.web.routes.artifacts import (
    ArtifactResourceView,
    artifact_resource_view,
)
from personal_agent.adapters.web.routes.conversation_errors import (
    conversation_failure_detail,
    conversation_failure_status_code,
)


logger = logging.getLogger(__name__)


class ConversationTurnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_artifact_refs: tuple[ResourceRef, ...] = ()
    session_id: str = Field(
        min_length=1, max_length=200, pattern=r"^[A-Za-z0-9._:-]+$"
    )
    text: str = Field(min_length=1, max_length=20_000)
    client_request_id: str = Field(min_length=1, max_length=200)
    create_session: bool = False
    interaction_mode: ConversationInteractionMode = Field(
        default="default",
        description="Retained for existing callers. Plan review follows the user request and plan action.",
    )


class ConversationTurnResumeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GoalCommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=20_000)


class PendingConversationTurn(BaseModel):
    turn_id: TurnId
    session_id: str
    disposition: Literal["pending"] = "pending"


class ConversationTurnSteerReceipt(BaseModel):
    turn_id: TurnId
    session_id: str
    client_request_id: str


class WorkspaceChangeDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command_digest: WorkspaceDigest
    decision: WorkspaceDecision


class ConversationTurnResponse(BaseModel):
    """HTTP projection of a turn with authenticated download paths."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    resources: tuple[ArtifactResourceView, ...] = ()
    turn_id: TurnId
    session_id: str
    disposition: ConversationTurnDisposition
    message: ConversationMessage
    pending_confirmation: WorkspaceChangeConfirmation | None = None
    working_plan: ConversationWorkingPlan | None = None


class ConversationHistoryTurnResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    turn_id: TurnId
    goal_round: GoalRoundSource | None = None
    messages: tuple[ConversationMessage, ...]
    progress_messages: tuple[ConversationMessage, ...]
    input_artifacts: tuple[ArtifactResourceView, ...]
    resources: tuple[ArtifactResourceView, ...]
    disposition: ConversationTurnDisposition | Literal["pending"]


def conversation_turn_response(view: ConversationTurnView) -> ConversationTurnResponse:
    return ConversationTurnResponse(
        resources=tuple(artifact_resource_view(resource) for resource in view.resources),
        turn_id=view.turn_id,
        session_id=view.session_id,
        disposition=view.disposition,
        message=view.message,
        pending_confirmation=view.pending_confirmation,
        working_plan=view.working_plan,
    )


def register_conversation_routes(
    app: FastAPI,
    *,
    service: AgentService,
) -> None:
    stream_turns: set[asyncio.Task[ConversationTurnResponse | JSONResponse]] = set()

    def observe_stream_completion(task: asyncio.Task[ConversationTurnResponse | JSONResponse]) -> None:
        stream_turns.discard(task)
        # A disconnected subscriber no longer awaits the result. The registered turn remains queryable.
        if not task.cancelled():
            task.exception()

    def require_turn(turn_id: str, principal: AuthenticatedPrincipal) -> InteractionTrace:
        trace = service.conversation_trace(turn_id, principal=principal)
        if trace is None:
            raise ConversationOperationNotFound("conversation turn not found")
        return trace

    def goal_result(session_id: SessionId, principal: AuthenticatedPrincipal, command: str | None = None) -> JSONResponse:
        try:
            view = service.session_goal(session_id, principal=principal, command=command)
        except EntryPolicyDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (PermissionError, ConversationOperationNotFound):
            raise HTTPException(status_code=404, detail="Resource not found.") from None
        except SessionGoalError as exc:
            invalid = exc.code in {"GOAL_COMMAND_INVALID", "GOAL_INVALID_EDIT", "GOAL_INVALID_MAX_ROUNDS"}
            raise HTTPException(status_code=422 if invalid else 409, detail=exc.code) from exc
        return JSONResponse(content=view.tool_value())

    @app.get("/api/conversation/sessions/{session_id}/goal", response_model=SessionGoalView)
    def read_session_goal(session_id: SessionId, request: Request):
        return goal_result(session_id, resolve_principal(request))

    @app.post("/api/conversation/sessions/{session_id}/goal", response_model=SessionGoalView)
    def command_session_goal(session_id: SessionId, body: GoalCommandRequest, request: Request):
        return goal_result(session_id, resolve_principal(request), body.text)

    @app.get("/api/conversation/sessions", response_model=tuple[ConversationSessionSummary, ...])
    def list_conversation_sessions(request: Request) -> tuple[ConversationSessionSummary, ...]:
        principal = resolve_principal(request)
        try:
            return service.list_conversation_sessions(principal=principal)
        except EntryPolicyDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @app.get("/api/conversation/sessions/{session_id}/turns",
             response_model=tuple[ConversationHistoryTurnResponse, ...])
    def conversation_session_history(
        session_id: SessionId, request: Request,
    ) -> tuple[ConversationHistoryTurnResponse, ...]:
        principal = resolve_principal(request)
        try:
            history = service.conversation_session_history(session_id, principal=principal)
        except EntryPolicyDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (PermissionError, ConversationOperationNotFound):
            raise HTTPException(status_code=404, detail="Resource not found.") from None
        return tuple(
            ConversationHistoryTurnResponse(
                turn_id=turn.turn_id,
                goal_round=turn.goal_round,
                messages=turn.messages,
                progress_messages=turn.progress_messages,
                disposition=turn.disposition,
                input_artifacts=tuple(artifact_resource_view(resource) for resource in turn.input_artifacts),
                resources=tuple(artifact_resource_view(resource) for resource in turn.resources),
            )
            for turn in history
        )

    @app.post("/api/conversation/turns/{turn_id}/workspace-changes/decision",
              response_model=WorkspaceChangeReceipt)
    def decide_workspace_changes(
        turn_id: TurnId, body: WorkspaceChangeDecisionRequest, request: Request,
    ) -> WorkspaceChangeReceipt:
        principal = resolve_principal(request)
        try:
            trace = require_turn(turn_id, principal)
            return service.decide_workspace_changes(
                session_id=trace.session_id, turn_id=turn_id,
                principal=principal, command_digest=body.command_digest, decision=body.decision,
            )
        except EntryPolicyDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (PermissionError, ConversationOperationNotFound):
            raise HTTPException(status_code=404, detail="Resource not found.") from None
        except ConversationOperationConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    def web_turn(
        body: ConversationTurnRequest | ConversationTurnResumeRequest,
        principal: AuthenticatedPrincipal,
        on_turn_stopping: Callable[[], None] | None,
        *,
        turn_id: str | None = None,
        on_registered: Callable[[str], None] | None = None,
    ) -> ConversationTurnResponse | JSONResponse:
        try:
            if isinstance(body, ConversationTurnRequest):
                session_id = body.session_id
                turn_id = submitted_turn_id(principal, session_id, body.client_request_id)
                try:
                    message = ConversationMessage(role="user", content=body.text)
                except ValueError as exc:
                    raise ConversationInputError("当前用户消息不合法") from exc
                try:
                    view = service.converse(
                        session_id=session_id, message=message, client_request_id=body.client_request_id,
                        create_session=body.create_session, principal=principal, source_platform="web",
                        interaction_mode=body.interaction_mode, input_artifact_refs=body.input_artifact_refs,
                        on_registered=on_registered, on_turn_stopping=on_turn_stopping,
                    )
                except ConversationTurnPending:
                    pending = PendingConversationTurn(turn_id=turn_id, session_id=session_id)
                    return JSONResponse(status_code=202, content=pending.model_dump(mode="json"))
            else:
                if turn_id is None:
                    raise ConversationOperationNotFound("conversation turn not found")
                existing = require_turn(turn_id, principal)
                view = service.converse(
                    session_id=existing.session_id, turn_id=turn_id,
                    principal=principal, source_platform="web", on_turn_stopping=on_turn_stopping,
                )
            return conversation_turn_response(view)
        except ConversationInputError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ConversationTurnBlocked as exc:
            raise HTTPException(status_code=409, detail={"message": str(exc), "turn_id": exc.turn_id}) from exc
        except ConversationOperationConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except EntryPolicyDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ConversationOperationNotFound, PermissionError):
            raise HTTPException(status_code=404, detail="Resource not found.") from None
        except ConversationFailure as exc:
            raise HTTPException(
                status_code=conversation_failure_status_code(exc),
                detail=conversation_failure_detail(exc),
            ) from exc
        except Exception as exc:
            logger.error("Conversation turn failed error_type=%s", type(exc).__name__)
            raise HTTPException(
                status_code=500, detail=conversation_failure_detail(exc)
            ) from exc

    @app.post("/api/conversation/turns", response_model=ConversationTurnResponse | SessionGoalView,
              response_model_exclude_none=True, responses={
                  200: {"content": {"text/event-stream": {}}},
                  202: {"model": PendingConversationTurn},
              })
    async def conversation_turn(body: ConversationTurnRequest, request: Request):
        principal = resolve_principal(request)
        if is_goal_command(body.text):
            if body.input_artifact_refs:
                raise HTTPException(status_code=422, detail="请在用户消息中提交附件，再通过 Goal 命令继续。")
            return await asyncio.to_thread(goal_result, body.session_id, principal, body.text)
        on_turn_stopping = request.app.state.context.on_turn_stopping
        if "text/event-stream" not in request.headers.get("accept", "").lower():
            return await asyncio.to_thread(web_turn, body, principal, on_turn_stopping)
        loop = asyncio.get_running_loop()
        registered: asyncio.Future[str] = loop.create_future()

        def record_registration(turn_id: str) -> None:
            if not registered.done():
                registered.set_result(turn_id)

        def registered_in_thread(turn_id: str) -> None:
            loop.call_soon_threadsafe(record_registration, turn_id)

        result = asyncio.create_task(asyncio.to_thread(
            web_turn, body, principal, on_turn_stopping, on_registered=registered_in_thread,
        ))
        stream_turns.add(result)
        result.add_done_callback(observe_stream_completion)
        await asyncio.wait((registered, result), return_when=asyncio.FIRST_COMPLETED)
        if not registered.done():
            return await result

        async def events():
            turn_id = registered.result()
            yield sse_event("status", {"turn_id": turn_id, "session_id": body.session_id})
            try:
                response = await asyncio.shield(result)
            except HTTPException as exc:
                yield sse_event("error", {"status_code": exc.status_code, "detail": exc.detail})
                return
            if isinstance(response, JSONResponse):
                yield sse_event("pending", {"turn_id": turn_id, "session_id": body.session_id})
                return
            answer = response.message.content
            built_answer = ""
            for chunk in chunk_answer(answer):
                built_answer += chunk
                yield sse_event("answer_delta", {"delta": chunk, "answer": built_answer})
            yield sse_event("done", {
                "reply": answer, "answer": answer, "disposition": response.disposition,
                "turn_id": turn_id, "session_id": body.session_id,
                "resources": [resource.model_dump(mode="json") for resource in response.resources],
                "pending_confirmation": (
                    response.pending_confirmation.model_dump(mode="json") if response.pending_confirmation else None
                ),
            })

        return StreamingResponse(events(), media_type="text/event-stream", headers={
            "Cache-Control": "no-cache", "X-Accel-Buffering": "no",
        })

    @app.post("/api/conversation/turns/{turn_id}/resume", response_model=ConversationTurnResponse,
              response_model_exclude_none=True)
    def resume_conversation_turn(turn_id: TurnId, body: ConversationTurnResumeRequest, request: Request):
        return web_turn(
            body, resolve_principal(request), request.app.state.context.on_turn_stopping, turn_id=turn_id,
        )

    @app.post("/api/conversation/turns/{turn_id}/steer", response_model=ConversationTurnSteerReceipt, status_code=202)
    def steer_conversation_turn(turn_id: TurnId, body: TurnSteeringRequest, request: Request):
        principal = resolve_principal(request)
        try:
            trace = service.steer_conversation_turn(turn_id, principal=principal, request=body)
        except (ConversationOperationNotFound, PermissionError):
            raise HTTPException(status_code=404, detail="Resource not found.") from None
        except ConversationOperationConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except EntryPolicyDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return ConversationTurnSteerReceipt(turn_id=turn_id, session_id=trace.session_id,
                                            client_request_id=body.client_request_id)

    @app.get("/api/conversation/turns/{turn_id}", response_model=InteractionTrace)
    def conversation_trace(
        turn_id: TurnId,
        request: Request,
    ):
        principal = resolve_principal(request)
        try:
            service.authorize_entry(principal, "web", preflight=True)
            trace = require_turn(turn_id, principal)
        except EntryPolicyDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ConversationOperationNotFound, PermissionError):
            raise HTTPException(status_code=404, detail="Resource not found.") from None
        return trace

    @app.get("/api/conversation/turns/{turn_id}/metrics", response_model=TurnMetricsView)
    def conversation_metrics(turn_id: TurnId, request: Request, step: Annotated[int | None, Query(ge=1)] = None):
        if set(request.query_params) - {"step"} or len(request.query_params.getlist("step")) > 1:
            raise HTTPException(status_code=422, detail="此查询只接受一个可选的 step 参数。")
        try:
            return service.conversation_metrics(
                turn_id, step_no=step, principal=resolve_principal(request), include_audit=is_admin(request),
            )
        except EntryPolicyDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ConversationOperationNotFound, PermissionError):
            raise HTTPException(status_code=404, detail="Resource not found.") from None

    @app.get("/api/conversation/sessions/{session_id}/metrics", response_model=SessionMetricsView)
    def conversation_session_metrics(session_id: SessionId, request: Request) -> SessionMetricsView:
        if request.query_params:
            raise HTTPException(status_code=422, detail="会话指标覆盖整段会话。")
        try:
            return service.conversation_session_metrics(session_id, principal=resolve_principal(request),
                                                        include_audit=is_admin(request))
        except EntryPolicyDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ConversationOperationNotFound, PermissionError):
            raise HTTPException(status_code=404, detail="Resource not found.") from None
