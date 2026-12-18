"""Model-facing submission boundary for a separately enabled Plan Mode."""

from collections.abc import Callable
from typing import Annotated, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from personal_agent.kernel.contracts.answer_result import ConversationAnswerSegment
from personal_agent.kernel.prompt_registry import PromptCatalog

from personal_agent.plugins.core.tools.control_tools import ControlTool, ControlToolCall, ControlToolContext, ControlToolResult, control_definition
from .errors import ConversationOperationConflict
from .models import DecisionFeedback, FinalMessage, InteractionTrace, ModelCallDisposition
from .plan_mode import PlanTextRef, direct_user_task


class ExitPlanModeArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    plan: Annotated[str, Field(min_length=1, max_length=20_000)] | PlanTextRef


def required_plan_review_feedback(prompts: PromptCatalog) -> DecisionFeedback:
    instruction = prompts.get("conversation.plan_mode.exit.required").template
    return DecisionFeedback(action_id="exit_plan_mode", reason_code="plan_review_boundary_required",
                            message=instruction, repairable_fields=("plan",), required_repair=instruction)


def review_answer(trace: InteractionTrace, answer: FinalMessage, *, prompts: PromptCatalog,
                  test_mode: bool) -> FinalMessage | DecisionFeedback:
    """A Web plan can exist even if the preset omits the tool for submitting it."""
    if trace.plan_mode is None or not trace.plan_mode.active:
        return answer
    if direct_user_task(trace) and not test_mode:
        return required_plan_review_feedback(prompts)
    notice = ConversationAnswerSegment(text=prompts.get("conversation.plan_mode.channel_required").template)
    return FinalMessage(disposition="limitation", segments=(*answer.segments, notice))


def exit_plan_mode_tool(
    prompts: PromptCatalog, resolve_text: Callable[[InteractionTrace, PlanTextRef], str] | None = None,
) -> ControlTool:
    def settle(call: ControlToolCall, context: ControlToolContext) -> ControlToolResult:
        trace = context.trace
        state = trace.plan_mode
        if not direct_user_task(trace) or state is None or state.phase != "planning" or trace.current_step_no < 1:
            return ControlToolResult(feedback=DecisionFeedback(action_id=call.call_id,
                reason_code="plan_mode_unavailable", message=prompts.get("conversation.plan_mode.exit.unavailable").template))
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
            return ControlToolResult(feedback=required_plan_review_feedback(prompts).model_copy(
                update={"action_id": call.call_id}))
        return ControlToolResult(change=proposed, disposition=ModelCallDisposition(
            call_id=call.call_id, operation="exit_plan_mode", status="accepted", plan_revision=proposed.revision))

    return ControlTool(control_definition(
        "exit_plan_mode", "exit_plan_mode", prompts.get("conversation.plan_mode.exit.description").template,
        ExitPlanModeArguments.model_json_schema(), failure="provider_action_plan_payload_invalid",
    ), ExitPlanModeArguments, settle, review_in_order=True,
        available_when=lambda trace: direct_user_task(trace) and trace.plan_mode is not None)
