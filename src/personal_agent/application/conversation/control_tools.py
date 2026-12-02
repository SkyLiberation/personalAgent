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
    ConversationAnswerSegment,
    ConversationWorkingPlan,
    DecisionFeedback,
    FinalMessage,
    InteractionTrace,
    ModelCallDisposition,
    RequestClarificationArguments,
    RestrictExecutionArguments,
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
    working_plan: ConversationWorkingPlan | None
    has_business_calls: bool


@dataclass(frozen=True, slots=True)
class ControlToolResult:
    disposition: ModelCallDisposition | None = None
    feedback: DecisionFeedback | None = None
    final: FinalMessage | None = None


@dataclass(frozen=True, slots=True)
class ControlTool:
    definition: ModelActionDefinition
    arguments_type: type[BaseModel]
    settle: Callable[[ControlToolCall, ControlToolContext], ControlToolResult]
    review_in_order: Callable[[BaseModel], bool] | None = None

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


def clarification_tool(prompts: PromptCatalog) -> ControlTool:
    def settle(call: ControlToolCall, context: ControlToolContext) -> ControlToolResult:
        arguments = cast(RequestClarificationArguments, call.arguments)
        return ControlToolResult(
            disposition=ModelCallDisposition(call_id=call.call_id, operation="request_clarification", status="accepted"),
            final=FinalMessage(disposition="clarification_required",
                               segments=(ConversationAnswerSegment(text=arguments.question),)),
        )

    return ControlTool(control_definition(
        CLARIFICATION_TOOL, "request_clarification", prompts.get("conversation.clarification.description").template,
        RequestClarificationArguments.model_json_schema(),
        failure="provider_action_clarification_payload_invalid", exclusive=True,
    ), RequestClarificationArguments, settle)


def restriction_tool(prompts: PromptCatalog) -> ControlTool:
    def settle(call: ControlToolCall, context: ControlToolContext) -> ControlToolResult:
        arguments = cast(RestrictExecutionArguments, call.arguments)
        return ControlToolResult(disposition=ModelCallDisposition(
            call_id=call.call_id, operation="restrict_execution", status="accepted", restriction=arguments.mode,
        ))

    return ControlTool(control_definition(
        "control_restrict_execution", "restrict_execution",
        prompts.get("conversation.execution_restriction.description").template,
        RestrictExecutionArguments.model_json_schema(),
        failure="provider_action_restriction_payload_invalid", exclusive=True,
    ), RestrictExecutionArguments, settle)
