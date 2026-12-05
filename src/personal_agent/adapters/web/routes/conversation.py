from __future__ import annotations

import asyncio
from contextlib import ExitStack, contextmanager
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel, ConfigDict, Field

from personal_agent.application.conversation import (
    ConversationMessage,
    ConversationFailure,
    ConversationInputError,
    ConversationOperationConflict,
    ConversationOperationNotFound,
    ConversationTurnView,
    ConversationWorkingPlan,
)
from personal_agent.application.conversation.errors import ConversationTurnBlocked, ConversationTurnPending
from personal_agent.application.conversation.session_goal import SessionGoalError, SessionGoalView
from personal_agent.application.conversation.session_inbox import (
    SessionInput, SessionInputConflict, SessionInputReceipt,
)
from personal_agent.adapters.web.routes.entry_serializers import sse_event
from personal_agent.application.conversation.observation.session_observation import (
    ObservationCursorError, ObservationSnapshot, ObservedTurn,
)
from personal_agent.application.conversation.observation.task_outcome import TaskTurn, TaskWatermarkExpired
from personal_agent.application.conversation.models import (
    ConversationSessionSummary,
    ConversationTurnDisposition,
    InteractionTrace,
    PlanReviewResolution,
    PlanReviewVote,
)
from personal_agent.application.conversation.workspace_changes import (
    Decision as WorkspaceDecision, Digest as WorkspaceDigest, WorkspaceChangeConfirmation, WorkspaceChangeReceipt,
)
from personal_agent.orchestration.service import AgentService
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.policy import EntryPolicyDenied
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


WebSessionId = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9._:-]+$")]


class ConversationTurnResumeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GoalCommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=20_000)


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


class ObservedTurnResponse(ObservedTurn):
    input_artifacts: tuple[ArtifactResourceView, ...] = ()
    resources: tuple[ArtifactResourceView, ...] = ()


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


def observed_turn_response(turn: ObservedTurn) -> ObservedTurnResponse:
    return ObservedTurnResponse(
        **turn.model_dump(mode="python", exclude={"input_artifacts", "resources"}),
        input_artifacts=tuple(artifact_resource_view(item) for item in turn.input_artifacts),
        resources=tuple(artifact_resource_view(item) for item in turn.resources),
    )


def observation_event(frame) -> str:
    payload = frame.model_dump(mode="json", exclude={"turns"})
    payload["turns"] = [observed_turn_response(turn).model_dump(mode="json") for turn in frame.turns]
    if frame.goal is not None:
        payload["goal"] = frame.goal.tool_value()
    kind = "snapshot" if isinstance(frame, ObservationSnapshot) else "changes"
    return f"id: {frame.cursor}\n" + sse_event(kind, payload)


def register_conversation_routes(
    app: FastAPI,
    *,
    service: AgentService,
) -> None:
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
             response_model=tuple[ObservedTurnResponse, ...])
    def conversation_session_history(
        session_id: SessionId, request: Request,
    ) -> tuple[ObservedTurnResponse, ...]:
        principal = resolve_principal(request)
        try:
            history = service.conversation_session_history(session_id, principal=principal)
        except EntryPolicyDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (PermissionError, ConversationOperationNotFound):
            raise HTTPException(status_code=404, detail="Resource not found.") from None
        return tuple(observed_turn_response(turn) for turn in history)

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

    @contextmanager
    def input_errors():
        try:
            yield
        except (ConversationOperationNotFound, PermissionError, FileNotFoundError, KeyError):
            raise HTTPException(status_code=404, detail="Resource not found.") from None
        except EntryPolicyDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except SessionInputConflict as exc:
            raise HTTPException(status_code=409, detail={"code": exc.code, "turn_id": exc.turn_id}) from exc
        except ConversationInputError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    inputs_path = "/api/conversation/sessions/{session_id}/inputs"

    @app.post(inputs_path, response_model=SessionInputReceipt, status_code=202)
    def submit_input(session_id: WebSessionId, body: SessionInput, request: Request) -> SessionInputReceipt:
        with input_errors():
            return service.submit_session_input(resolve_principal(request), session_id, body)

    @app.get(inputs_path, response_model=tuple[SessionInputReceipt, ...])
    def session_inputs(session_id: WebSessionId, request: Request,
                       after: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 100):
        with input_errors():
            return service.session_inputs(resolve_principal(request), session_id, after=after, limit=limit)

    @app.get(inputs_path + "/{request_id}", response_model=SessionInputReceipt)
    def session_input(session_id: WebSessionId, request_id: str, request: Request):
        with input_errors():
            return service.session_input(resolve_principal(request), session_id, request_id)

    @app.delete(inputs_path + "/{request_id}", response_model=SessionInputReceipt)
    def withdraw_input(session_id: WebSessionId, request_id: str, request: Request):
        with input_errors():
            return service.withdraw_session_input(resolve_principal(request), session_id, request_id)

    @app.post("/api/conversation/turns/{turn_id}/plan-review/decision", response_model=PlanReviewResolution)
    def plan_review_decision(turn_id: TurnId, body: PlanReviewVote, request: Request):
        with input_errors():
            try:
                return service.resolve_plan_review(resolve_principal(request), turn_id, body)
            except ConversationOperationConflict as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/api/conversation/sessions/{session_id}/tasks/{origin_turn_id}")
    def read_task_outcome(
        session_id: WebSessionId, origin_turn_id: TurnId, request: Request,
        at: Annotated[str | None, Query(max_length=100)] = None,
        after: Annotated[str | None, Query(max_length=140)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 30,
    ):
        task = ParentTaskBinding(principal=resolve_principal(request), session_id=session_id, turn_id=origin_turn_id)
        with input_errors():
            try:
                result = service.read_task_outcome(task, at=at, after=after, limit=limit)
            except ObservationCursorError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except TaskWatermarkExpired as exc:
                raise HTTPException(status_code=409, detail={"code": "task_watermark_expired"}) from exc
            except ConversationOperationConflict as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
        payload = result.model_dump(mode="json", exclude={"items"})
        payload["items"] = [
            {**item.model_dump(mode="json", exclude={"turn"}), "turn": observed_turn_response(item.turn).model_dump(mode="json")}
            if isinstance(item, TaskTurn) else item.model_dump(mode="json")
            for item in result.items
        ]
        return payload

    @app.get("/api/conversation/sessions/{session_id}/observe")
    async def observe_session(session_id: WebSessionId, request: Request,
                              after: Annotated[str | None, Query(max_length=100)] = None):
        headers = request.headers.getlist("last-event-id")
        if (len(headers) > 1 or len(request.query_params.getlist("after")) > 1
                or (after is not None and headers and after != headers[0])):
            raise HTTPException(400, detail="会话游标冲突。")
        cursor = after if after is not None else (headers[0] if headers else None)
        principal = resolve_principal(request)
        loop = asyncio.get_running_loop()
        notified = asyncio.Event()
        stack = ExitStack()
        stack.enter_context(service.subscribe_session(principal, session_id,
            lambda: loop.call_soon_threadsafe(notified.set)))
        try:
            with input_errors():
                first = await asyncio.to_thread(service.observe_session, principal, session_id, cursor)
        except ObservationCursorError as exc:
            stack.close()
            raise HTTPException(400, detail="无效的会话游标。") from exc
        except BaseException:
            stack.close()
            raise

        def authorized_event(frame) -> str:
            event = observation_event(frame)
            service.authorize_entry(principal, "web", preflight=True)
            return event

        async def events():
            initial, position = first, cursor
            try:
                if initial is not None:
                    position = initial.cursor
                    yield authorized_event(initial)
                while True:
                    notified.clear()
                    frame = await asyncio.to_thread(service.observe_session, principal, session_id, position)
                    if frame is not None:
                        position = frame.cursor
                        yield authorized_event(frame)
                        continue
                    yield ": observing\n\n"
                    try:
                        await asyncio.wait_for(notified.wait(), timeout=3)
                    except TimeoutError:
                        pass
            except (EntryPolicyDenied, ConversationOperationNotFound, PermissionError):
                return
            finally:
                stack.close()

        return StreamingResponse(events(), media_type="text/event-stream", background=BackgroundTask(stack.close),
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.post("/api/conversation/turns/{turn_id}/resume", response_model=ConversationTurnResponse,
              response_model_exclude_none=True)
    def resume_conversation_turn(turn_id: TurnId, body: ConversationTurnResumeRequest, request: Request):
        principal = resolve_principal(request)
        try:
            trace = require_turn(turn_id, principal)
            return conversation_turn_response(service.converse(session_id=trace.session_id, turn_id=turn_id,
                principal=principal, source_platform="web", on_turn_stopping=request.app.state.context.on_turn_stopping))
        except EntryPolicyDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ConversationOperationNotFound, PermissionError):
            raise HTTPException(status_code=404, detail="Resource not found.") from None
        except ConversationTurnBlocked as exc:
            raise HTTPException(status_code=409, detail={"message": str(exc), "turn_id": exc.turn_id}) from exc
        except (ConversationOperationConflict, ConversationTurnPending) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ConversationFailure as exc:
            raise HTTPException(status_code=conversation_failure_status_code(exc),
                                detail=conversation_failure_detail(exc)) from exc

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
        if is_admin(request):
            return trace
        return JSONResponse(trace.model_dump(mode="json", exclude={
            "history_activations": True, "model_decisions": {"__all__": {"history"}},
        }))
