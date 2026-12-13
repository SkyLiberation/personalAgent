"""Declaration, binding and effects of Conversation-local controls."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

from pydantic import BaseModel

from personal_agent.capabilities.contracts.model import (
    ModelActionDefinition,
    ModelControlBinding,
    StructuredOutputFailureCode,
    ToolStepHandlerKey,
)
from personal_agent.kernel.prompt_registry import PromptCatalog

from .models import (
    DecisionFeedback,
    InteractionTrace,
    ModelCallDisposition,
    RequestClarificationArguments,
    RestrictExecutionArguments,
)
from .errors import ConversationOperationConflict
from .user_questions import UserQuestion
from .plan_mode import PlanModeState, enter_natural_plan_mode
from .todo import TodoSnapshot, TodoVersionRef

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
    todo: TodoSnapshot | None
    bound_todo: TodoVersionRef | None
    step_no: int
    has_business_calls: bool


@dataclass(frozen=True, slots=True)
class ControlToolResult:
    disposition: ModelCallDisposition | None = None
    feedback: DecisionFeedback | None = None
    question: UserQuestion | None = None
    plan_mode: PlanModeState | None = None
    todo: TodoSnapshot | None = None


@dataclass(frozen=True, slots=True)
class ControlTool:
    definition: ModelActionDefinition
    arguments_type: type[BaseModel]
    settle: Callable[[ControlToolCall, ControlToolContext], ControlToolResult]
    review_in_order: Callable[[BaseModel], bool] | None = None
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
            self.review_in_order is not None and self.review_in_order(arguments),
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


def clarification_tool(prompts: PromptCatalog, can_ask: Callable[[InteractionTrace], bool]) -> ControlTool:
    def settle(call: ControlToolCall, context: ControlToolContext) -> ControlToolResult:
        arguments = cast(RequestClarificationArguments, call.arguments)
        return ControlToolResult(
            disposition=ModelCallDisposition(call_id=call.call_id, operation="request_clarification", status="accepted"),
            question=UserQuestion(call_id=call.call_id, step_no=context.step_no, question=arguments.question),
        )

    return ControlTool(control_definition(
        CLARIFICATION_TOOL, "request_clarification", prompts.get("conversation.clarification.description").template,
        RequestClarificationArguments.model_json_schema(),
        failure="provider_action_clarification_payload_invalid", exclusive=True,
    ), RequestClarificationArguments, settle, available_when=can_ask)


def restriction_tool(prompts: PromptCatalog) -> ControlTool:
    def settle(call: ControlToolCall, context: ControlToolContext) -> ControlToolResult:
        arguments = cast(RestrictExecutionArguments, call.arguments)
        plan_mode = None
        if arguments.mode == "plan_review":
            try:
                plan_mode = enter_natural_plan_mode(context.trace)
            except ConversationOperationConflict:
                return ControlToolResult(feedback=DecisionFeedback(action_id=call.call_id,
                    reason_code="plan_entry_refused", message=prompts.get("conversation.plan_mode.entry_refused").template))
        elif context.has_business_calls:
            return ControlToolResult(feedback=DecisionFeedback(action_id=call.call_id,
                reason_code="execution_restriction_exclusive", message=prompts.get("conversation.plan_mode.restriction_alone").template))
        return ControlToolResult(disposition=ModelCallDisposition(
            call_id=call.call_id, operation="restrict_execution", status="accepted", restriction=arguments.mode,
        ), plan_mode=plan_mode)

    return ControlTool(control_definition(
        "control_restrict_execution", "restrict_execution",
        prompts.get("conversation.execution_restriction.description").template,
        RestrictExecutionArguments.model_json_schema(),
        failure="provider_action_restriction_payload_invalid",
    ), RestrictExecutionArguments, settle)
