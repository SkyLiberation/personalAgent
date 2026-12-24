from __future__ import annotations

from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request

from personal_agent.application.conversation.models import (
    ConversationSessionSummary,
)
from personal_agent.application.conversation.observation.session_observation import (
    ObservationCursorError,
)
from personal_agent.application.conversation.observation.task_outcome import (
    TaskTurn,
    TaskWatermarkExpired,
)
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import (
    SessionId,
    TurnId,
)
from personal_agent.plugins.api.session_controller.contracts import (
    CreatedSession,
    CreateSession,
)
from personal_agent.plugins.api.session_controller.controller import SessionController

from ._shared import resolve_principal
from .conversation import (
    ObservedTurnResponse,
    WebSessionId,
    observed_turn_response,
    session_errors,
)


def register_sessions_routes(app: FastAPI, controller: SessionController) -> None:
    @app.post("/api/sessions", response_model=CreatedSession, status_code=201)
    def create_session(body: CreateSession, request: Request) -> CreatedSession:
        with session_errors():
            return controller.lifecycle.create(resolve_principal(request), body)

    @app.get("/api/sessions", response_model=tuple[ConversationSessionSummary, ...])
    def list_conversation_sessions(
        request: Request,
    ) -> tuple[ConversationSessionSummary, ...]:
        with session_errors():
            return controller.queries.list_sessions(resolve_principal(request))

    @app.get(
        "/api/sessions/{session_id}/turns",
        response_model=tuple[ObservedTurnResponse, ...],
    )
    def conversation_session_history(
        session_id: SessionId,
        request: Request,
    ) -> tuple[ObservedTurnResponse, ...]:
        with session_errors():
            history = controller.queries.history(resolve_principal(request), session_id)
        return tuple(observed_turn_response(turn) for turn in history)

    @app.get("/api/sessions/{session_id}/tasks/{origin_turn_id}")
    def read_task_outcome(
        session_id: WebSessionId,
        origin_turn_id: TurnId,
        request: Request,
        at: Annotated[str | None, Query(max_length=100)] = None,
        after: Annotated[str | None, Query(max_length=140)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 30,
    ):
        task = ParentTaskBinding(
            principal=resolve_principal(request),
            session_id=session_id,
            turn_id=origin_turn_id,
        )
        with session_errors():
            try:
                result = controller.queries.read_task_outcome(
                    task, at=at, after=after, limit=limit
                )
            except ObservationCursorError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except TaskWatermarkExpired as exc:
                raise HTTPException(
                    status_code=409, detail={"code": "task_watermark_expired"}
                ) from exc
        payload = result.model_dump(mode="json", exclude={"items"})
        payload["items"] = [
            {
                **item.model_dump(mode="json", exclude={"turn"}),
                "turn": observed_turn_response(item.turn).model_dump(mode="json"),
            }
            if isinstance(item, TaskTurn)
            else item.model_dump(mode="json")
            for item in result.items
        ]
        return payload
