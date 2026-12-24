from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from personal_agent.application.conversation import (
    ConversationOperationNotFound,
)
from personal_agent.application.conversation.models import (
    InteractionTrace,
)
from personal_agent.kernel.contracts.policy import EntryPolicyDenied
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    TurnId,
)
from personal_agent.orchestration.service import AgentService

from ._shared import is_admin, resolve_principal


def register_trace_route(app: FastAPI, service: AgentService) -> None:
    def require_turn(
        turn_id: str, principal: AuthenticatedPrincipal
    ) -> InteractionTrace:
        trace = service.conversation_trace(turn_id, principal=principal)
        if trace is None:
            raise ConversationOperationNotFound("conversation turn not found")
        return trace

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
        return JSONResponse(
            trace.model_dump(
                mode="json",
                exclude={
                    "history_activations": True,
                    "model_decisions": {"__all__": {"history"}},
                },
            )
        )
