from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from personal_agent.application.conversation import (
    ConversationFailure,
    ConversationOperationConflict,
    ConversationOperationNotFound,
)
from personal_agent.application.conversation.approvals import (
    ApprovalDecisionReceipt,
)
from personal_agent.application.conversation.errors import (
    ConversationModelRetryWaiting,
    ConversationTurnBlocked,
    ConversationTurnPending,
)
from personal_agent.application.conversation.plan_mode import (
    PlanModeCommand,
    PlanModeSelection,
    PlanReviewResolution,
    PlanReviewVote,
)
from personal_agent.application.conversation.user_questions import (
    ClarificationReply,
)
from personal_agent.kernel.contracts.policy import EntryPolicyDenied
from personal_agent.kernel.contracts.scope import (
    TurnId,
)
from personal_agent.plugins.api.session_controller.controller import SessionController

from ._shared import resolve_principal
from .conversation import (
    ApprovalDecisionRequest,
    ConversationModelRetryResponse,
    ConversationTurnResponse,
    ConversationTurnResumeRequest,
    QuestionAnswerRequest,
    WebSessionId,
    conversation_turn_response,
    session_errors,
)
from .conversation_errors import conversation_failure_status_code


def register_session_turns_routes(app: FastAPI, controller: SessionController) -> None:
    @app.post(
        "/api/sessions/{session_id}/turns/{turn_id}/stop",
        response_model=ConversationTurnResponse,
        response_model_exclude_none=True,
    )
    def stop_turn(
        session_id: WebSessionId, turn_id: TurnId, request: Request
    ) -> ConversationTurnResponse:
        with session_errors():
            return conversation_turn_response(
                controller.turns.stop(resolve_principal(request), session_id, turn_id)
            )

    @app.put("/api/sessions/{session_id}/plan-mode", response_model=PlanModeSelection)
    def set_plan_mode(
        session_id: WebSessionId, body: PlanModeCommand, request: Request
    ):
        with session_errors():
            return controller.turns.set_plan_mode(
                resolve_principal(request), session_id, body
            )

    interaction_path = "/api/sessions/{session_id}/turns/{turn_id}"

    @app.post(
        interaction_path + "/questions/{request_id}/answer",
        response_model=ClarificationReply | PlanReviewResolution,
    )
    def answer_user_question(
        session_id: WebSessionId,
        turn_id: TurnId,
        request_id: str,
        body: QuestionAnswerRequest | PlanReviewVote,
        request: Request,
    ):
        with session_errors():
            principal = resolve_principal(request)
            if isinstance(body, PlanReviewVote):
                return controller.turns.answer_plan_review(
                    principal=principal,
                    session_id=session_id,
                    turn_id=turn_id,
                    request_id=request_id,
                    vote=body,
                )
            return controller.turns.answer_question(
                principal=principal,
                session_id=session_id,
                turn_id=turn_id,
                request_id=request_id,
                answer=body.answer,
            )

    @app.post(
        interaction_path + "/approvals/{request_id}/decision",
        response_model=ApprovalDecisionReceipt,
    )
    def decide_approval(
        session_id: WebSessionId,
        turn_id: TurnId,
        request_id: str,
        body: ApprovalDecisionRequest,
        request: Request,
    ):
        with session_errors():
            return controller.turns.decide_approval(
                principal=resolve_principal(request),
                session_id=session_id,
                turn_id=turn_id,
                request_id=request_id,
                command_digest=body.command_digest,
                decision=body.decision,
            )

    @app.post(
        "/api/sessions/{session_id}/turns/{turn_id}/resume",
        response_model=ConversationTurnResponse,
        response_model_exclude_none=True,
        responses={202: {"model": ConversationModelRetryResponse}},
    )
    def resume_conversation_turn(
        session_id: WebSessionId,
        turn_id: TurnId,
        body: ConversationTurnResumeRequest,
        request: Request,
    ):
        principal = resolve_principal(request)
        try:
            view = controller.turns.resume(principal, session_id, turn_id)
            if view.failure is not None:
                raise HTTPException(
                    status_code=conversation_failure_status_code(view.failure),
                    detail=view.failure.model_dump(mode="json", exclude_none=True),
                )
            return conversation_turn_response(view)
        except ConversationModelRetryWaiting as exc:
            waiting = ConversationModelRetryResponse(
                turn_id=exc.turn_id,
                session_id=exc.session_id,
                retry_at=exc.plan.retry_at,
            )
            return JSONResponse(
                status_code=202, content=waiting.model_dump(mode="json")
            )
        except EntryPolicyDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ConversationOperationNotFound, PermissionError):
            raise HTTPException(status_code=404, detail="Resource not found.") from None
        except ConversationTurnBlocked as exc:
            raise HTTPException(
                status_code=409, detail={"message": str(exc), "turn_id": exc.turn_id}
            ) from exc
        except (ConversationOperationConflict, ConversationTurnPending) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ConversationFailure as exc:
            failure = exc.public_detail
            raise HTTPException(
                status_code=conversation_failure_status_code(failure),
                detail=failure.model_dump(mode="json", exclude_none=True),
            ) from exc
