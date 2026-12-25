"""Model-facing submission boundary for a separately enabled Plan Mode."""

from collections.abc import Callable
from typing import Annotated, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from personal_agent.kernel.contracts.answer_result import ConversationAnswerSegment

from personal_agent.plugins.core.tools.control_tools import ControlTool, ControlToolCall, ControlToolContext, ControlToolResult, control_definition
from .errors import ConversationOperationConflict
from .models import DecisionFeedback, FinalMessage, InteractionTrace, ModelCallDisposition
from .plan_mode import PlanTextRef, direct_user_task

PLAN_MODE_EXIT_REQUIRED_TEXT = (
    'Submit the complete proposal through exit_plan_mode. The user must decide whether '
    'implementation can start.'
)

PLAN_MODE_EXIT_DESCRIPTION = (
    'In plan mode, submit a complete Markdown plan with its scope, verified basis, approach and '
    'expected deliverable. To reuse the current plan, supply only its plan_id and revision. Wait '
    "for the user's decision after this step."
)

PLAN_MODE_EXIT_UNAVAILABLE_TEXT = (
    "This task has no active plan to review. Continue based on the user's request or deliver a "
    'written proposal.'
)


class ExitPlanModeArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    plan: Annotated[str, Field(min_length=1, max_length=20_000)] | PlanTextRef


def required_plan_review_feedback() -> DecisionFeedback:
    instruction = PLAN_MODE_EXIT_REQUIRED_TEXT
    return DecisionFeedback(action_id="exit_plan_mode", reason_code="plan_review_boundary_required",
                            message=instruction, repairable_fields=("plan",), required_repair=instruction)


def review_answer(trace: InteractionTrace, answer: FinalMessage, *, test_mode: bool) -> FinalMessage | DecisionFeedback:
    """A Web plan can exist even if the preset omits the tool for submitting it."""
    if trace.plan_mode is None or not trace.plan_mode.active:
        return answer
    if direct_user_task(trace) and not test_mode:
        return required_plan_review_feedback()
    notice = ConversationAnswerSegment(text='Formal plan review is available in the Web conversation.')
    return FinalMessage(disposition="limitation", segments=(*answer.segments, notice))


def exit_plan_mode_tool(
    resolve_text: Callable[[InteractionTrace, PlanTextRef], str] | None = None,
) -> ControlTool:
    def settle(call: ControlToolCall, context: ControlToolContext) -> ControlToolResult:
        trace = context.trace
        state = trace.plan_mode
        if not direct_user_task(trace) or state is None or state.phase != "planning" or trace.current_step_no < 1:
            return ControlToolResult(feedback=DecisionFeedback(action_id=call.call_id,
                reason_code="plan_mode_unavailable", message=PLAN_MODE_EXIT_UNAVAILABLE_TEXT))
        arguments = cast(ExitPlanModeArguments, call.arguments)
        try:
            if isinstance(arguments.plan, str):
                markdown = arguments.plan
            elif resolve_text is None:
                markdown = state.text_for(arguments.plan)
            else:
                markdown = resolve_text(trace, arguments.plan)
            proposed = state.submit(markdown, call.call_id, trace.current_step_no)
        except (ConversationOperationConflict, ValidationError):
            return ControlToolResult(feedback=required_plan_review_feedback().model_copy(
                update={"action_id": call.call_id}))
        return ControlToolResult(change=proposed, disposition=ModelCallDisposition(
            call_id=call.call_id, operation="exit_plan_mode", status="accepted", plan_revision=proposed.revision))

    return ControlTool(control_definition(
        "exit_plan_mode", "exit_plan_mode", PLAN_MODE_EXIT_DESCRIPTION,
        ExitPlanModeArguments.model_json_schema(), failure="provider_action_plan_payload_invalid",
    ), ExitPlanModeArguments, settle, review_in_order=True,
        available_when=lambda trace: direct_user_task(trace) and trace.plan_mode is not None)
