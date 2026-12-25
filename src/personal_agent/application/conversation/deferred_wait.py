"""Shared wait arguments and pending-result feedback for jobs and subagents."""

from pydantic import BaseModel, ConfigDict, Field

from personal_agent.application.conversation.deferred_results import AWAIT_RESULTS
from personal_agent.application.conversation.models import DecisionFeedback
from personal_agent.capabilities.contracts.model import ModelActionDefinition
from personal_agent.kernel.contracts.background import (
    DeferredWorkRef,
)

DEFERRED_PENDING_WAIT_TEXT = (
    'Background work or results are still pending. Review available results and use {tool} if '
    'you need to wait.'
)

DEFERRED_PENDING_TEXT = (
    'Background work or results are still pending. Review the required results before submitting '
    'your final answer.'
)


def pending_results_feedback(actions: tuple[ModelActionDefinition, ...]) -> DecisionFeedback:
    names = {action.target_name: action.name for action in actions if action.kind == "tool"}
    wait = names.get(AWAIT_RESULTS) or names.get("wait_agent")
    message = (
        DEFERRED_PENDING_WAIT_TEXT.format(tool=wait)
        if wait
        else DEFERRED_PENDING_TEXT
    )
    return DecisionFeedback(action_id="deferred_results", reason_code="deferred_results_pending", message=message)


class _Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AwaitResults(_Arguments):
    refs: tuple[DeferredWorkRef, ...] = Field(min_length=1, max_length=16)
    timeout_ms: int | None = Field(
        default=None, gt=0, description=(
            "Maximum duration of this wait in milliseconds. Omit or pass null to use the task's wait "
            'deadline. On timeout the current turn resumes and background work keeps running.'
        )
    )
    progress: str | None = Field(default=None, max_length=4000)
