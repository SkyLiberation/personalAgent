"""HTTP request and response models shared by session routes."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from personal_agent.application.conversation import (
    ConversationInputError,
    ConversationMessage,
    ConversationOperationConflict,
    ConversationOperationNotFound,
    ConversationTurnView,
)
from personal_agent.application.conversation.approvals import (
    ApprovalDecision,
    CommandDigest,
)
from personal_agent.application.conversation.errors import (
    ConversationFailureDetail,
)
from personal_agent.application.conversation.interaction_views import PendingInteraction
from personal_agent.application.conversation.models import (
    ConversationTurnDisposition,
)
from personal_agent.application.conversation.observation.session_observation import (
    ObservedTurn,
    PlanModeView,
)
from personal_agent.application.conversation.session_inbox import (
    SessionInputConflict,
)
from personal_agent.application.conversation.todo import TodoSnapshot
from personal_agent.application.conversation.user_questions import (
    AnswerText,
)
from personal_agent.kernel.contracts.policy import EntryPolicyDenied
from personal_agent.kernel.contracts.scope import (
    SessionId,
    TurnId,
)

from .artifacts import (
    ArtifactResourceView,
    artifact_resource_view,
)

WebSessionId = Annotated[
    str, Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9._:-]+$")
]


class ConversationTurnResumeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ApprovalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command_digest: CommandDigest
    decision: ApprovalDecision


class QuestionAnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: AnswerText


class ConversationTurnResponse(BaseModel):
    """HTTP projection of a turn with authenticated download paths."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    resources: tuple[ArtifactResourceView, ...] = ()
    turn_id: TurnId
    session_id: str
    disposition: ConversationTurnDisposition
    message: ConversationMessage
    pending_interaction: PendingInteraction | None = None
    plan_mode: PlanModeView | None = None
    todo: TodoSnapshot | None = None
    failure: ConversationFailureDetail | None = None


class ConversationModelRetryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    turn_id: TurnId
    session_id: SessionId
    disposition: Literal["waiting_model_retry"] = "waiting_model_retry"
    retry_at: AwareDatetime


class ObservedTurnResponse(ObservedTurn):
    input_artifacts: tuple[ArtifactResourceView, ...] = ()
    resources: tuple[ArtifactResourceView, ...] = ()


def conversation_turn_response(view: ConversationTurnView) -> ConversationTurnResponse:
    mode = view.plan_mode
    return ConversationTurnResponse(
        resources=tuple(
            artifact_resource_view(resource) for resource in view.resources
        ),
        turn_id=view.turn_id,
        session_id=view.session_id,
        disposition=view.disposition,
        message=view.message,
        pending_interaction=view.pending_interaction,
        plan_mode=PlanModeView(
            plan_id=mode.plan_id,
            phase=mode.phase,
            reviews=mode.reviews,
            decisions=mode.decisions,
        )
        if mode is not None
        else None,
        todo=view.todo,
        failure=view.failure,
    )


def observed_turn_response(turn: ObservedTurn) -> ObservedTurnResponse:
    return ObservedTurnResponse(
        **turn.model_dump(mode="python", exclude={"input_artifacts", "resources"}),
        input_artifacts=tuple(
            artifact_resource_view(item) for item in turn.input_artifacts
        ),
        resources=tuple(artifact_resource_view(item) for item in turn.resources),
    )


@contextmanager
def session_errors():
    try:
        yield
    except (
        ConversationOperationNotFound,
        PermissionError,
        FileNotFoundError,
        KeyError,
    ):
        raise HTTPException(status_code=404, detail="Resource not found.") from None
    except EntryPolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except SessionInputConflict as exc:
        raise HTTPException(
            status_code=409, detail={"code": exc.code, "turn_id": exc.turn_id}
        ) from exc
    except ConversationOperationConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ConversationInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
