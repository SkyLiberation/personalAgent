"""Dispatch a prepared main step, decode its sealed response and commit the result."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from personal_agent.application.conversation.answer_results import DirectAnswerResult
from personal_agent.application.conversation.errors import (
    ConversationFailure,
    ConversationOperationConflict,
)
from personal_agent.application.conversation.model_actions import (
    DecodedToolBatch,
    decode_model_action_invocations,
    pair_native_argument_failures,
    provider_action_feedback,
)
from personal_agent.application.conversation.models import (
    AnswerResultInvocation,
    ConversationTurnView,
    DecisionFeedback,
    FinalMessage,
    InteractionTrace,
    ToolCallInterval,
)
from personal_agent.capabilities.contracts.model import StructuredOutputFailure
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.logging_utils import log_event
from personal_agent.plugins.core.agent.events import AgentEvents
from personal_agent.plugins.core.tools.session_tools import SessionTools

from .model_calls import ModelCalls
from .requests import LoopRequests, PreparedStep
from .step_settlement import StepSettlement, TurnProgress

SERVICE_ANSWER_RESULT_REPAIR = (
    'Submit complete visible body text or a valid native operation according to the current '
    'answer module. This body text was not accepted.'
)

SERVICE_FINAL_OPERATION_REPAIR = (
    'Correct the operation using its current Schema and an allowed base-draft ID. This complete '
    'operation was not applied.'
)


_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SealedToolBatch:
    decision: DecodedToolBatch
    origin: ModelToolOrigin


@dataclass(frozen=True, slots=True)
class ModelDecisions:
    calls: ModelCalls
    settlement: StepSettlement
    requests: LoopRequests
    agent_events: AgentEvents
    answer_result: DirectAnswerResult
    tools: SessionTools
    action_diagnostics_reveal_field_names: bool

    def advance(
        self, work: TurnProgress, trace: InteractionTrace,
    ) -> ConversationTurnView | FinalMessage | SealedToolBatch | None:
        rejected: list[ToolCallInterval] = []
        result = self._decide(work, trace, rejected)
        if isinstance(result, ConversationTurnView):
            return result
        decision, response, composition, feedback = result
        latest = self.calls.journal.get(work.turn_id)
        work.inputs = list(latest.inputs)
        work.usage = self.calls.record_model_usage(latest.usage, response, model_turn=True, run_ref=work.turn_id)
        if not any(item.turn_index == composition.turn_index for item in work.composition):
            work.composition.append(composition)
        self.settlement.commit(work, model_response=response, consume_step=False)
        if feedback is not None:
            work.inputs.append(feedback)
            self.settlement.commit(work, tool_intervals=tuple(rejected))
            return None
        if isinstance(decision, FinalMessage):
            return decision
        if not isinstance(decision, DecodedToolBatch) or not response.response_records:
            raise ConversationOperationConflict("动作派发缺少已封存的主模型响应")
        origin = ModelToolOrigin(invocation_id=response.response_records[-1].invocation_id)
        return SealedToolBatch(decision, origin)

    def _decide(self, work: TurnProgress, trace: InteractionTrace, rejected_intervals: list[ToolCallInterval]):
        run_ref = trace.turn_id
        try:
            step = self.requests.prepare(work)
            if isinstance(step, ConversationTurnView):
                return step
            return self._decide_once(step, run_ref, rejected_intervals)
        except ConversationFailure as failure:
            self.agent_events.request_failed(trace, failure.reason_code)
            if failure.reason_code != "provider_context_overflow" or failure.operation != "agent_interaction_turn":
                raise
            retry = self.requests.replace_overflow(work, trace)
            if retry is None:
                raise
        try:
            return self._decide_once(retry, run_ref, rejected_intervals)
        except ConversationFailure as failure:
            self.agent_events.request_failed(trace, failure.reason_code)
            raise

    def _decide_once(self, step: PreparedStep, run_ref: str, rejected_intervals: list[ToolCallInterval]):
        request, composition = step.request, step.composition
        provider_protocol_error = None
        try:
            response = self.calls.generate_model(
                request, run_ref=run_ref, deferred=step.deferred, history=step.history,
                composition=composition, prepared=step.prepared, replaces=step.replaces,
            )
        except StructuredOutputFailure as error:
            if error.response is None:
                raise
            response = error.response
            provider_protocol_error = error
        response_invocation_id = response.response_records[-1].invocation_id if response.response_records else None
        responded_steps = self.calls.journal.get(run_ref).responded_steps
        response_record = next((record for record in reversed(responded_steps)
            if record.invocation_id == response_invocation_id), None)
        composition = composition.model_copy(update={
            "invocation_id": response_invocation_id,
            "turn_index": responded_steps.index(response_record) if response_record is not None else composition.turn_index,
            "input_tokens": response.input_tokens})
        bound_request = self.calls.model_invocations.model_request(run_ref, response_record) if response_record is not None else request
        decode_started = datetime.now(UTC)
        try:
            assistant = response.assistant_message
            invocations = response.action_invocations
            if provider_protocol_error is not None:
                if provider_protocol_error.reason_code not in {
                    "provider_action_arguments_invalid_json", "provider_action_arguments_not_object",
                }:
                    raise provider_protocol_error
                invocations = pair_native_argument_failures(assistant)
                if not invocations:
                    raise provider_protocol_error
            has_calls = bool(invocations or (assistant is not None and assistant.call_ids))
            if has_calls:
                if response_record is None:
                    raise ConversationOperationConflict("模型调用缺少已封存的主模型响应")
                tool_step = self.tools.restore(bound_request.action_definitions, response_record)
                decision = decode_model_action_invocations(
                    invocations, tool_step,
                    reveal_invalid_action_field_names=self.action_diagnostics_reveal_field_names)
            else:
                try:
                    decision = self.answer_result.decode_assistant_message(assistant)
                except ValueError as error:
                    return None, response, composition, DecisionFeedback(
                        action_id="assistant_message", reason_code="answer_result_payload_invalid",
                        message=str(error), repairable_fields=("content",),
                        required_repair=SERVICE_ANSWER_RESULT_REPAIR)
            if isinstance(decision, AnswerResultInvocation):
                try:
                    decision = self.answer_result.decode_operation(decision)
                except ValueError as error:
                    return None, response, composition, DecisionFeedback(
                        action_id=response.action_invocations[0].call_id, reason_code="answer_result_payload_invalid",
                        message=str(error), repairable_fields=("arguments",),
                        required_repair=SERVICE_FINAL_OPERATION_REPAIR)
        except StructuredOutputFailure as exc:
            log_event(
                _LOGGER,
                logging.WARNING,
                "conversation.model_action_repair",
                component="conversation_interaction_loop",
                failure_stage="application_action_decode",
                operation=exc.operation,
                reason_code=exc.reason_code,
                action_name=exc.action_name,
                action_kind=exc.action_kind,
                action_field_paths=exc.field_paths or None,
                action_error_types=exc.error_types or None,
            )
            feedback = provider_action_feedback(
                exc, response.action_invocations, available_actions=tuple(action.name for action in bound_request.action_definitions))
            if response_record is not None and response_record.assistant is not None:
                controls = {item.name for item in bound_request.action_definitions
                            if item.kind != "tool" or item.control is not None}
                native_calls = response_record.assistant.payload.get("tool_calls") or ()
                rejected_intervals.extend(ToolCallInterval.settle_batch(
                    (call["id"] for call in native_calls if not isinstance(call.get("function"), dict)
                     or not isinstance(call["function"].get("name"), str) or call["function"]["name"] not in controls),
                    decode_started))
                if response_record.assistant.call_ids:
                    feedback = feedback.before_dispatch(batch=response_record.assistant.call_ids)
            return None, response, composition, feedback
        return decision, response, composition, None
