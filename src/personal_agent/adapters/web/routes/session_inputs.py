from __future__ import annotations

from typing import Annotated

from fastapi import FastAPI, Query, Request

from personal_agent.application.conversation.session_inbox import (
    SessionInput,
    SessionInputReceipt,
)
from personal_agent.plugins.api.session_controller.controller import SessionController

from ._shared import resolve_principal
from .conversation import (
    WebSessionId,
    session_errors,
)


def register_session_inputs_routes(app: FastAPI, controller: SessionController) -> None:
    inputs_path = "/api/sessions/{session_id}/inputs"

    @app.post(inputs_path, response_model=SessionInputReceipt, status_code=202)
    def submit_input(
        session_id: WebSessionId, body: SessionInput, request: Request
    ) -> SessionInputReceipt:
        with session_errors():
            return controller.inputs.submit(
                resolve_principal(request), session_id, body
            )

    @app.get(inputs_path, response_model=tuple[SessionInputReceipt, ...])
    def session_inputs(
        session_id: WebSessionId,
        request: Request,
        after: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=100)] = 100,
    ):
        with session_errors():
            return controller.inputs.list_inputs(
                resolve_principal(request), session_id, after=after, limit=limit
            )

    @app.get(inputs_path + "/{request_id}", response_model=SessionInputReceipt)
    def session_input(session_id: WebSessionId, request_id: str, request: Request):
        with session_errors():
            return controller.inputs.receipt(
                resolve_principal(request), session_id, request_id
            )

    @app.delete(inputs_path + "/{request_id}", response_model=SessionInputReceipt)
    def withdraw_input(session_id: WebSessionId, request_id: str, request: Request):
        with session_errors():
            return controller.inputs.withdraw(
                resolve_principal(request), session_id, request_id
            )
