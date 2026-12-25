"""Declaration, binding and effects of Conversation-local controls."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

from pydantic import BaseModel

from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.models import (
    BasicRestrictionArguments,
    DecisionFeedback,
    InteractionTrace,
    ModelCallDisposition,
    RequestClarificationArguments,
    RestrictExecutionArguments,
    TurnContextComposition,
)
from personal_agent.application.conversation.plan_mode import (
    PlanModeState,
    enter_natural_plan_mode,
)
from personal_agent.application.conversation.todo import TodoSnapshot
from personal_agent.application.conversation.user_questions import UserQuestion
from personal_agent.capabilities.contracts.model import (
    ModelActionDefinition,
    ModelControlBinding,
    StructuredOutputFailureCode,
    ToolStepHandlerKey,
)

EXECUTION_RESTRICTION_DESCRIPTION = (
    'When the user explicitly asks for read-only work, plan review before execution, or a pause, '
    'call this tool alone before taking action. Use read_only for reading, plan_review for '
    'review, and paused to stop execution.'
)

EXECUTION_RESTRICTION_BASIC_TEXT = (
    'When the user explicitly requests read-only work or a pause, call this tool alone before '
    'acting. Use read_only for reading and paused to pause execution.'
)

CLARIFICATION_DESCRIPTION = (
    'Ask the user one specific question and wait for a reply before continuing. Use this only '
    'when essential input cannot be obtained from existing information or available tools and '
    'requires the user to supply or decide it. The question is displayed directly to the user. '
    'Invoke this action alone.'
)

PLAN_MODE_RESTRICTION_ALONE_TEXT = (
    'Submit a read-only or pause restriction on its own. Choose later actions using the '
    'effective restriction.'
)

PLAN_MODE_ENTRY_REFUSED_TEXT = (
    'This task cannot enter a pre-implementation review. Preserve the recorded execution facts '
    'and explain the limitation.'
)


CLARIFICATION_TOOL = "control_request_clarification"


@dataclass(frozen=True, slots=True)
class ControlToolCall:
    call_id: str
    name: str
    handler_key: ToolStepHandlerKey
    arguments: BaseModel | None
    review_in_order: bool


@dataclass(frozen=True, slots=True)
class ControlToolContext:
    trace: InteractionTrace
    composition: TurnContextComposition | None
    step_no: int
    has_business_calls: bool


@dataclass(frozen=True, slots=True)
class ControlToolResult:
    disposition: ModelCallDisposition | None = None
    feedback: DecisionFeedback | None = None
    change: UserQuestion | PlanModeState | TodoSnapshot | None = None

    def __post_init__(self) -> None:
        if (self.disposition is None) == (self.feedback is None):
            raise ValueError("控制调用必须且只能返回处置或拒绝反馈")
        if self.change is not None and self.disposition is None:
            raise ValueError("拒绝的控制调用不能改变会话状态")

    @property
    def suspends(self) -> bool:
        return isinstance(self.change, UserQuestion)

    def project(self, prior: InteractionTrace) -> InteractionTrace:
        """Only declared control facts can change. The writer validates the complete revision."""
        change = self.change
        if isinstance(change, UserQuestion):
            return prior.model_copy(update={"questions": (*prior.questions, change)})
        if isinstance(change, PlanModeState):
            return prior.model_copy(update={"plan_mode": change})
        if isinstance(change, TodoSnapshot):
            if change != prior.todo and change.ref.writer_turn_id == prior.turn_id:
                return prior.model_copy(update={"todo_revisions": (*prior.todo_revisions, change)})
        return prior


@dataclass(frozen=True, slots=True)
class ControlTool:
    definition: ModelActionDefinition
    arguments_type: type[BaseModel]
    settle: Callable[[ControlToolCall, ControlToolContext], ControlToolResult]
    review_in_order: bool = False
    unavailable: Callable[[ControlToolCall], DecisionFeedback] | None = None
    planning_safe: bool = True
    available_in_job: bool = False
    available_when: Callable[[InteractionTrace], bool] | None = None

    def available(self, trace: InteractionTrace) -> bool:
        return ((trace.job_result is None or self.available_in_job)
                and (self.planning_safe or "plan_review" not in trace.execution_restrictions)
                and (self.available_when is None or self.available_when(trace)))

    @property
    def key(self) -> ToolStepHandlerKey:
        binding = self.definition.control
        if binding is None:
            raise ValueError("Control tool declaration is missing its handler binding")
        return binding.handler_key

    def bind(self, call_id: str, payload: dict[str, Any]) -> ControlToolCall:
        arguments = self.arguments_type.model_validate(payload)
        return ControlToolCall(
            call_id, self.definition.name, self.key, arguments,
            self.review_in_order,
        )


def control_definition(
    name: str, target: str, description: str, schema: dict[str, Any], *,
    failure: StructuredOutputFailureCode, exclusive: bool = False,
) -> ModelActionDefinition:
    return ModelActionDefinition(
        name=name, kind="tool", target_name=target, description=description, input_schema=schema, strict=False,
        control=ModelControlBinding(
            handler_key=f"{target}.v1", exclusive_submission=exclusive, payload_failure=failure,
        ),
    )


def clarification_tool(can_ask: Callable[[InteractionTrace], bool]) -> ControlTool:
    def settle(call: ControlToolCall, context: ControlToolContext) -> ControlToolResult:
        arguments = cast(RequestClarificationArguments, call.arguments)
        return ControlToolResult(
            disposition=ModelCallDisposition(call_id=call.call_id, operation="request_clarification", status="accepted"),
            change=UserQuestion(call_id=call.call_id, step_no=context.step_no, question=arguments.question),
        )

    return ControlTool(control_definition(
        CLARIFICATION_TOOL, "request_clarification", CLARIFICATION_DESCRIPTION,
        RequestClarificationArguments.model_json_schema(),
        failure="provider_action_clarification_payload_invalid", exclusive=True,
    ), RequestClarificationArguments, settle, available_when=can_ask,
        unavailable=lambda call: DecisionFeedback(action_id=call.call_id, action_name=call.name,
            reason_code="question_channel_unavailable", message="当前渠道无法接收该问题的答复。"))


def restriction_tool(*, allow_plan: bool) -> ControlTool:
    schema = RestrictExecutionArguments if allow_plan else BasicRestrictionArguments
    description = EXECUTION_RESTRICTION_DESCRIPTION if allow_plan else EXECUTION_RESTRICTION_BASIC_TEXT

    def settle(call: ControlToolCall, context: ControlToolContext) -> ControlToolResult:
        arguments = cast(RestrictExecutionArguments | BasicRestrictionArguments, call.arguments)
        plan_mode = None
        if arguments.mode == "plan_review":
            try:
                plan_mode = enter_natural_plan_mode(context.trace)
            except ConversationOperationConflict:
                return ControlToolResult(feedback=DecisionFeedback(action_id=call.call_id,
                    reason_code="plan_entry_refused", message=PLAN_MODE_ENTRY_REFUSED_TEXT))
        elif context.has_business_calls:
            return ControlToolResult(feedback=DecisionFeedback(action_id=call.call_id,
                reason_code="execution_restriction_exclusive", message=PLAN_MODE_RESTRICTION_ALONE_TEXT))
        return ControlToolResult(disposition=ModelCallDisposition(
            call_id=call.call_id, operation="restrict_execution", status="accepted", restriction=arguments.mode,
        ), change=plan_mode)

    return ControlTool(control_definition(
        "control_restrict_execution", "restrict_execution",
        description,
        schema.model_json_schema(),
        failure="provider_action_restriction_payload_invalid",
    ), schema, settle)
