"""Normalize Conversation answers and explicit turn status reports."""

from dataclasses import dataclass

from personal_agent.capabilities.contracts.model import ModelActionDefinition, ModelAssistantMessage
from personal_agent.kernel.llm_schemas import model_tool_wire_name
from personal_agent.kernel.contracts.answer_result import AnswerResultConfig, ConversationAnswerSegment

from .models import (
    AnswerResultInvocation, FinalMessage, ReportTurnStatusArguments,
)

ANSWER_ASSISTANT_MESSAGE_INVALID_TEXT = 'An ordinary answer must come from a valid assistant message with no tool calls.'

ANSWER_VISIBLE_BODY_MISSING_TEXT = 'The model has not returned a nonempty visible body; reasoning cannot serve as the answer.'

ANSWER_REPORT_STATUS_DESCRIPTION = (
    'Report a concrete limitation or failure that prevents this turn from progressing. Explain '
    'the known cause and its impact on the requested result in message. Call this tool by '
    'itself.'
)


@dataclass(frozen=True)
class DirectAnswerResult:
    config: AnswerResultConfig

    def action_definitions(self) -> tuple[ModelActionDefinition, ...]:
        return (ModelActionDefinition(
            name=model_tool_wire_name("control_report_turn_status"),
            kind="answer_result",
            target_name="report_turn_status",
            description=ANSWER_REPORT_STATUS_DESCRIPTION,
            input_schema=ReportTurnStatusArguments.model_json_schema(),
            strict=False,
        ),)

    def decode_operation(self, invocation: AnswerResultInvocation) -> FinalMessage:
        if invocation.operation != "report_turn_status":
            raise ValueError('This operation is not available in the current answer module.')
        args = ReportTurnStatusArguments.model_validate(invocation.arguments)
        return FinalMessage(disposition=args.disposition, segments=(ConversationAnswerSegment(text=args.message),))

    def decode_assistant_message(self, message: ModelAssistantMessage | None) -> FinalMessage:
        """Interpret the original visible body without inventing a tool call."""
        if message is None or message.call_ids:
            raise ValueError(ANSWER_ASSISTANT_MESSAGE_INVALID_TEXT)
        text = message.visible_text
        if text is None or not text.strip():
            raise ValueError(ANSWER_VISIBLE_BODY_MISSING_TEXT)
        return FinalMessage(disposition="answer", segments=(ConversationAnswerSegment(text=text),))
