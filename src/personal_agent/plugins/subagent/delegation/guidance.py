"""Contribute collaboration instructions and reject duplicate waits."""

from personal_agent.application.conversation.deferred_results import AWAIT_RESULTS
from personal_agent.application.conversation.models import (
    DecisionFeedback,
    ToolCallProposal,
)
from personal_agent.application.conversation.tools.collaboration import (
    CollaborationPolicy,
)
from personal_agent.kernel.contracts.prompt import PromptSpec
from personal_agent.plugins.core.system_prompt.sections import (
    PromptContext,
    PromptProvider,
    PromptSection,
)

WAIT_FOR_WORK = PromptSpec('conversation.deferred_work', '2026-12-03.en.v2', (
    'For a background command that must be tracked and reported, use Bash run_in_background and '
    'retain its job handle. Acceptance records acceptance only. Continue independent work. When '
    'the current reply must contain a result, use await_results. Put any full explanations the '
    'user needs upfront in progress. If the user wants you to end this turn and send the result in '
    "a separate turn later, submit this turn's final answer with the known status and handle as "
    'soon as you have it. Do not wait for the job to finish in that case. Send follow-up questions '
    'to the existing child session and gather the required evidence before delivering its result.'
))

WAIT_FOR_RESULTS = PromptSpec('conversation.deferred.wait', 'v1-en.1', (
    'Acceptance only confirms that work was queued. Use await_results for specific pending work '
    'and check the results before delivery.'
))

COMMUNICATION = PromptSpec('conversation.team.communication', 'v1-en.1', (
    'Use the member list to identify yourself, the lead and recipients. Use only available '
    'actions. Specify the result needed when handing work to another member. Collect actual '
    'results before reporting. Do not message yourself.'
))


def collaboration_guidance(
    policies: tuple[CollaborationPolicy, ...],
    *,
    jobs: bool,
) -> PromptProvider:
    def wait_prompt(context: PromptContext) -> PromptSpec | None:
        if AWAIT_RESULTS in context.actions:
            return WAIT_FOR_WORK if jobs and "bash" in context.actions else WAIT_FOR_RESULTS
        return None

    def team_prompt(context: PromptContext) -> PromptSpec | None:
        if "list_agents" in context.actions:
            return next((item.prompt for item in policies if item.required <= context.actions), COMMUNICATION)
        return None

    waits = (WAIT_FOR_WORK, WAIT_FOR_RESULTS)
    teams = dict.fromkeys([*(item.prompt for item in policies), COMMUNICATION])
    return PromptProvider(
        (
            *(PromptSection(item, when=lambda c, spec=item: spec == wait_prompt(c)) for item in waits),
            *(PromptSection(item, when=lambda c, spec=item: spec == team_prompt(c)) for item in teams),
        )
    )


def deferred_batch_rejections(
    actions: tuple[ToolCallProposal, ...],
) -> tuple[DecisionFeedback, ...]:
    waits = [action for action in actions if action.tool_name == AWAIT_RESULTS]
    if len(waits) < 2:
        return ()
    return tuple(
        DecisionFeedback(
            action_id=action.action_id,
            action_name=action.tool_name,
            reason_code="duplicate_await_results",
            message='Use await_results once per step. You may include multiple work references in one call.',
        )
        for action in waits
    )
