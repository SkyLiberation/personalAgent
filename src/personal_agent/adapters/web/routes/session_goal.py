"""HTTP entry points for the optional session Goal."""

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from personal_agent.adapters.web.routes._shared import resolve_principal
from personal_agent.application.conversation.errors import ConversationOperationNotFound
from personal_agent.application.conversation.session_goal import SessionGoalError, SessionGoalView
from personal_agent.kernel.contracts.policy import EntryPolicyDenied
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId
from personal_agent.orchestration.service import AgentService


class GoalCommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=20_000)


def register_session_goal_routes(app: FastAPI, *, service: AgentService) -> None:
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
