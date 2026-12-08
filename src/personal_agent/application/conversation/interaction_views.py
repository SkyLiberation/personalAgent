"""Read-only user requests projected from their owning conversation facts."""

from typing import TYPE_CHECKING, Annotated, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue
from typing_extensions import TypeAliasType
from personal_agent.kernel.prompt_registry import PromptCatalog

from .approvals import CommandDigest
from .plan_mode import PlanReview
from .workspace_changes import WORKSPACE_CONFIRMATION_TEXT, WorkspaceChange, WorkspaceChangeOperation

if TYPE_CHECKING:
    from .models import InteractionTrace


class _RequestView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class QuestionRequest(_RequestView):
    disposition: ClassVar[Literal["question_required"]] = "question_required"
    type: Literal["user-questions/request"] = "user-questions/request"
    request_id: str
    intent: Literal["question"] = "question"
    question: str

    def notice(self, prompts: PromptCatalog) -> str:
        return self.question


class PlanReviewRequest(_RequestView):
    disposition: ClassVar[Literal["plan_ready"]] = "plan_ready"
    type: Literal["user-questions/request"] = "user-questions/request"
    request_id: str
    intent: Literal["plan-review"] = "plan-review"
    plan: PlanReview

    def notice(self, prompts: PromptCatalog) -> str:
        return prompts.get("conversation.service.plan_review_ready").template


class WorkspaceApprovalDetails(_RequestView):
    kind: Literal["workspace"] = "workspace"
    changes: tuple[WorkspaceChange, ...]


class MCPApprovalDetails(_RequestView):
    kind: Literal["mcp"] = "mcp"
    server_id: str
    tool_name: str
    arguments: dict[str, JsonValue]


class ApprovalRequest(_RequestView):
    disposition: ClassVar[Literal["confirmation_required"]] = "confirmation_required"
    type: Literal["approval/request"] = "approval/request"
    request_id: str
    command_digest: CommandDigest
    reason: str
    details: Annotated[WorkspaceApprovalDetails | MCPApprovalDetails, Field(discriminator="kind")]

    def notice(self, prompts: PromptCatalog) -> str:
        return self.reason


QuestionInteraction = TypeAliasType("QuestionInteraction",
    Annotated[QuestionRequest | PlanReviewRequest, Field(discriminator="intent")])
PendingInteraction = Annotated[QuestionInteraction | ApprovalRequest, Field(discriminator="type")]


def plan_review_request(plan: PlanReview) -> PlanReviewRequest:
    return PlanReviewRequest(request_id=plan.call_id, plan=plan)


def workspace_approval_request(operation: WorkspaceChangeOperation) -> ApprovalRequest:
    command = operation.command
    assert command.scope.task_id is not None  # Required by WorkspaceChangeCommand.
    return ApprovalRequest(request_id=command.scope.task_id, command_digest=command.digest,
                           reason=WORKSPACE_CONFIRMATION_TEXT,
                           details=WorkspaceApprovalDetails(changes=command.arguments.changes))


def pending_interaction(trace: "InteractionTrace") -> PendingInteraction | None:
    if trace.final_message is not None:
        return None
    if (question := trace.pending_question) is not None:
        return QuestionRequest(request_id=question.request_id, question=question.question)
    if (review := trace.pending_plan_review) is not None:
        return plan_review_request(review)
    if (approval := trace.pending_mcp_approval) is not None:
        return approval.public_request
    if (workspace := trace.pending_workspace_approval) is not None:
        return workspace_approval_request(workspace)
    return None
