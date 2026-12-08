"""Durable questions issued by a conversation step and answers submitted by its user."""

from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .errors import ConversationOperationConflict


AnswerText = Annotated[str, Field(min_length=1, max_length=32_000, pattern=r"\S")]


class ClarificationReply(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    request_id: str = Field(min_length=1)
    answer: AnswerText


QuestionClosure = Literal["cancelled", "expired", "channel_unavailable"]


class UserQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    request_id: str = Field(default_factory=lambda: uuid4().hex, min_length=1)
    call_id: str = Field(min_length=1)
    step_no: int = Field(ge=1)
    question: str = Field(min_length=1, max_length=2_000, pattern=r"\S")
    answer: AnswerText | None = None
    closed_reason: QuestionClosure | None = None

    @model_validator(mode="after")
    def single_outcome(self):
        if self.answer is not None and self.closed_reason is not None:
            raise ValueError("已答问题不能再取消")
        return self

    @property
    def pending(self) -> bool:
        return self.answer is None and self.closed_reason is None


def validate_question_progress(previous: tuple[UserQuestion, ...], current: tuple[UserQuestion, ...]) -> None:
    if previous == current:
        return
    if previous and previous[-1].pending:
        if (len(current) == len(previous) and previous[:-1] == current[:-1] and not current[-1].pending
                and current[-1].model_copy(update={"answer": None, "closed_reason": None}) == previous[-1]):
            return
    elif len(current) == len(previous) + 1 and current[:-1] == previous and current[-1].pending:
        return
    raise ConversationOperationConflict("澄清问题只能按原引用登记和答复一次")
