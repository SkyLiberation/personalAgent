"""Canonical Plan Mode and versioned review facts for one user Turn."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from personal_agent.kernel.contracts.scope import TurnId

from .errors import ConversationOperationConflict

if TYPE_CHECKING:
    from .models import InteractionTrace


PlanEntry = Literal["explicit", "natural"]
PlanPhase = Literal["planning", "review", "approved", "cancelled"]
PlanDecision = Literal["approve", "revise", "cancel"]
PlanSelectionState = Literal["queued", "applied", "cancelled", "refused"]
_PlanId = Annotated[str, Field(min_length=1, max_length=64)]
_PlanRevision = Annotated[int, Field(ge=1)]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PlanTextRef(_Record):
    plan_id: _PlanId
    revision: _PlanRevision


class PlanReview(PlanTextRef):
    markdown: str = Field(min_length=1, max_length=20_000)
    call_id: str = Field(min_length=1)
    step_no: int = Field(ge=1)

    @field_validator("markdown")
    @classmethod
    def nonblank(cls, markdown: str) -> str:
        if not markdown.strip():
            raise ValueError("计划正文不能为空")
        return markdown


class PlanReviewVote(PlanTextRef):
    decision: PlanDecision
    feedback: str | None = Field(default=None, max_length=20_000)

    @model_validator(mode="after")
    def revision_feedback(self) -> PlanReviewVote:
        if self.decision == "revise":
            if self.feedback is None or not self.feedback.strip():
                raise ValueError("要求修改时须填写意见")
        elif self.feedback is not None:
            raise ValueError("只有要求修改时可提交意见")
        return self


class PlanReviewResolution(PlanReviewVote):
    call_id: str = Field(min_length=1)
    after_step: int = Field(ge=1)


class PlanModeState(_Record):
    plan_id: _PlanId
    turn_id: TurnId
    entry: PlanEntry
    entered_after_step: int = Field(ge=0)
    reopened_after_revision: int = Field(default=0, ge=0)
    reviews: tuple[PlanReview, ...] = ()
    decisions: tuple[PlanReviewResolution, ...] = ()
    cancelled: bool = False

    @property
    def revision(self) -> int:
        return len(self.reviews)

    @property
    def phase(self) -> PlanPhase:
        if self.cancelled:
            return "cancelled"
        if self.revision == self.reopened_after_revision:
            return "planning"
        if len(self.decisions) < self.revision:
            return "review"
        return "approved" if self.decisions[-1].decision == "approve" else "planning"

    @property
    def active(self) -> bool:
        return self.phase in {"planning", "review"}

    @property
    def pending(self) -> PlanReview | None:
        return self.reviews[-1] if self.phase == "review" else None

    @property
    def approved(self) -> PlanReview | None:
        return self.reviews[-1] if self.phase == "approved" else None

    @classmethod
    def enter(cls, turn_id: TurnId, entry: PlanEntry, after_step: int) -> PlanModeState:
        return cls(plan_id=f"plan_{uuid4().hex}", turn_id=turn_id, entry=entry, entered_after_step=after_step)

    def reopen(self) -> PlanModeState:
        if self.phase != "approved":
            raise ConversationOperationConflict("只有已批准方案可以重新进入规划")
        return self.model_copy(update={"reopened_after_revision": self.revision})

    def submit(self, markdown: str, call_id: str, step_no: int) -> PlanModeState:
        if self.phase != "planning" or any(review.call_id == call_id for review in self.reviews):
            raise ConversationOperationConflict("当前任务无法提交新的审阅版本")
        review = PlanReview(plan_id=self.plan_id, revision=self.revision + 1,
                            markdown=markdown, call_id=call_id, step_no=step_no)
        return self.model_copy(update={"reviews": (*self.reviews, review)})

    def resolve(self, vote: PlanReviewVote) -> tuple[PlanModeState, PlanReviewResolution]:
        review = self.pending
        if review is None or (vote.plan_id, vote.revision) != (review.plan_id, review.revision):
            raise ConversationOperationConflict("待审方案的身份或版本已变化")
        resolution = PlanReviewResolution(**vote.model_dump(), call_id=review.call_id, after_step=review.step_no)
        return self.model_copy(update={"decisions": (*self.decisions, resolution),
                                       "cancelled": vote.decision == "cancel"}), resolution

    def cancel(self) -> PlanModeState:
        if self.pending is not None:
            return self.resolve(PlanReviewVote(plan_id=self.plan_id, revision=self.revision, decision="cancel"))[0]
        if self.phase != "planning":
            raise ConversationOperationConflict("当前任务没有可取消的规划")
        return self.model_copy(update={"cancelled": True})

    def text_for(self, reference: PlanTextRef) -> str:
        if reference.plan_id != self.plan_id or reference.revision != self.revision or not self.reviews:
            raise ConversationOperationConflict("方案正文引用已失效或不属于当前任务")
        return self.reviews[-1].markdown

    @model_validator(mode="after")
    def enforce_review_history(self) -> PlanModeState:
        if len(self.reviews) - len(self.decisions) not in {0, 1}:
            raise ValueError("审阅必须按版本顺序逐一结算")
        if any((review.plan_id, review.revision) != (self.plan_id, revision)
               for revision, review in enumerate(self.reviews, start=1)):
            raise ValueError("方案版本必须属于当前计划并连续递增")
        if any((review.call_id, review.step_no, review.plan_id, review.revision) !=
               (decision.call_id, decision.after_step, decision.plan_id, decision.revision)
               for review, decision in zip(self.reviews, self.decisions)):
            raise ValueError("用户决定必须绑定原版本与原调用")
        if self.reopened_after_revision and (self.reopened_after_revision > len(self.decisions)
                or self.decisions[self.reopened_after_revision - 1].decision != "approve"):
            raise ValueError("重新规划必须绑定已批准的方案版本")
        if self.cancelled and len(self.reviews) != len(self.decisions):
            raise ValueError("取消时必须结算待审版本")
        cancelled_votes = tuple(decision for decision in self.decisions if decision.decision == "cancel")
        if cancelled_votes and (not self.cancelled or cancelled_votes != self.decisions[-1:]):
            raise ValueError("取消决定必须终结规划")
        return self


class PlanModeCommand(_Record):
    client_request_id: str = Field(min_length=1, max_length=200)
    action: Literal["enter", "cancel"]
    target_turn_id: TurnId | None = None


class PlanModeSelection(_Record):
    client_request_id: str
    action: Literal["enter", "cancel"]
    target_turn_id: TurnId | None = None
    state: PlanSelectionState
    reason: str | None = None


class PlanChange(_Record):
    kind: Literal["plan"] = "plan"
    turn_id: TurnId | None = None
    plan_id: _PlanId | None = None
    plan_revision: int = Field(default=0, ge=0)
    phase: PlanPhase | Literal["queued", "refused"]
    trace_revision: int | None = Field(default=None, ge=1)
    selection: PlanModeSelection | None = None


def user_task(trace: InteractionTrace) -> bool:
    return bool(trace.goal_round is None and trace.job_result is None
                and trace.messages and trace.messages[-1].role == "user")


def direct_user_task(trace: InteractionTrace) -> bool:
    return trace.source_platform == "web" and not trace.session_id.startswith("child_") and user_task(trace)


def unsafe_execution_actions(trace: InteractionTrace) -> tuple[str, ...]:
    safe = {item.action_id for item in trace.inputs if getattr(item, "planning_safe_at_dispatch", False)}
    tracked = dict.fromkeys((*trace.execution_order, *(event.action_id for event in trace.mcp_write_dispatches)))
    return tuple(action_id for action_id in tracked if action_id not in safe)


def has_unsafe_execution(trace: InteractionTrace) -> bool:
    return bool(unsafe_execution_actions(trace))


def enter_natural_plan_mode(trace: InteractionTrace) -> PlanModeState:
    if not user_task(trace) or trace.final_message is not None:
        raise ConversationOperationConflict("只有当前用户任务可以在执行前进入规划")
    state = trace.plan_mode
    if state is not None and state.active:
        return state
    if state is not None:
        raise ConversationOperationConflict("请由用户明确开启新一轮方案审阅")
    if has_unsafe_execution(trace):
        raise ConversationOperationConflict("已有非规划安全操作开始，无法追认为事前审阅")
    return PlanModeState.enter(trace.turn_id, "natural", trace.current_step_no)
