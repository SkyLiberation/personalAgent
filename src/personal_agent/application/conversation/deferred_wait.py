"""Shared wait arguments and pending-result feedback for jobs and subagents."""

from pydantic import BaseModel, ConfigDict, Field

from personal_agent.application.conversation.deferred_results import AWAIT_RESULTS
from personal_agent.application.conversation.models import DecisionFeedback
from personal_agent.capabilities.contracts.model import ModelActionDefinition
from personal_agent.kernel.contracts.background import (
    DeferredWorkRef,
)
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS


def pending_results_feedback(actions: tuple[ModelActionDefinition, ...], prompts: PromptCatalog) -> DecisionFeedback:
    names = {action.target_name: action.name for action in actions if action.kind == "tool"}
    wait = names.get(AWAIT_RESULTS) or names.get("wait_agent")
    message = (
        prompts.render("conversation.deferred.pending_wait", tool=wait)
        if wait
        else prompts.get("conversation.deferred.pending").template
    )
    return DecisionFeedback(action_id="deferred_results", reason_code="deferred_results_pending", message=message)


class _Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AwaitResults(_Arguments):
    refs: tuple[DeferredWorkRef, ...] = Field(min_length=1, max_length=16)
    timeout_ms: int | None = Field(
        default=None, gt=0, description=DEFAULT_PROMPTS.get("conversation.deferred_wait.timeout_ms").template
    )
    progress: str | None = Field(default=None, max_length=4000)
