"""Contribute collaboration instructions and reject duplicate waits."""

from dataclasses import dataclass

from personal_agent.application.conversation.deferred_results import AWAIT_RESULTS
from personal_agent.application.conversation.models import (
    DecisionFeedback,
    ToolCallProposal,
)
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.plugins.core.system_prompt.sections import (
    PromptContext,
    PromptProvider,
    PromptSection,
)


@dataclass(frozen=True, slots=True)
class MemberPolicy:
    required: frozenset[str]
    prompt: str


def collaboration_guidance(
    prompts: PromptCatalog,
    policies: tuple[MemberPolicy, ...],
    *,
    jobs: bool,
) -> PromptProvider:
    def wait_prompt(context: PromptContext) -> str | None:
        if AWAIT_RESULTS in context.actions:
            return "conversation.deferred_work" if jobs and "bash" in context.actions else "conversation.deferred.wait"
        return None

    default = "conversation.team.communication"

    def team_prompt(context: PromptContext) -> str | None:
        if "list_agents" in context.actions:
            return next((item.prompt for item in policies if item.required <= context.actions), default)
        return None

    waits = ("conversation.deferred_work", "conversation.deferred.wait")
    teams = dict.fromkeys([*(item.prompt for item in policies), default])
    return PromptProvider(
        (
            *(PromptSection(prompts.get(key), when=lambda c, name=key: name == wait_prompt(c)) for key in waits),
            *(PromptSection(prompts.get(key), when=lambda c, name=key: name == team_prompt(c)) for key in teams),
        )
    )


def deferred_batch_rejections(
    actions: tuple[ToolCallProposal, ...], *, prompts: PromptCatalog
) -> tuple[DecisionFeedback, ...]:
    waits = [action for action in actions if action.tool_name == AWAIT_RESULTS]
    if len(waits) < 2:
        return ()
    return tuple(
        DecisionFeedback(
            action_id=action.action_id,
            action_name=action.tool_name,
            reason_code="duplicate_await_results",
            message=prompts.get("conversation.deferred.duplicate_wait").template,
        )
        for action in waits
    )
