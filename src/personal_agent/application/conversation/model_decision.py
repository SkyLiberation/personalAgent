"""Prepare or resume a main step, then decode the sealed response."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial

from pydantic import BaseModel

from personal_agent.capabilities.contracts.model import (
    ModelCapacityRefused,
    ModelInvocationUnavailable,
    ModelSelectionUnavailable,
    PreparedModelCall,
    StructuredOutputFailure,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.logging_utils import log_event
from personal_agent.kernel.prompt_registry import PromptCatalog

from .answer_results import DirectAnswerResult
from .control_tools import ControlToolCall
from .decision_request import DecisionRequestBuilder
from .deferred_results import result_owner
from .deferred_runtime import DeferredConversation, DeferredStep
from .errors import (
    ConversationFailure,
    ConversationOperationConflict,
)
from .final_delivery import FinalDelivery
from .history_models import InvocationHistoryBinding
from .journal import InMemoryInteractionJournal
from .model_actions import (
    DecodedToolBatch,
    decode_model_action_invocations,
    pair_native_argument_failures,
    provider_action_feedback,
)
from .model_calls import ModelCalls
from .model_history import LoopHistoryReader
from .models import (
    ActionObservation,
    AnswerResultInvocation,
    CommittedUsage,
    ConversationTurnView,
    DecisionFeedback,
    EffectiveCapabilities,
    FinalMessage,
    InteractionTrace,
    ToolCallInterval,
)
from .agent_events import AgentEvents
from .request_hooks import (
    RequestPreparation, OverflowRecovery,
    LoopDecisionProjection,
)
from .session_tools import SessionTools
from .step_settlement import StepSettlement, TurnProgress
from .task_context import TaskContext
from .todo_tools import todo_for_turn
from .tool_step import ToolStep

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SealedToolBatch:
    decision: DecodedToolBatch
    origin: ModelToolOrigin


@dataclass(frozen=True, slots=True)
class ModelDecisions:
    journal: InMemoryInteractionJournal
    calls: ModelCalls
    task: TaskContext
    settlement: StepSettlement
    decision_requests: DecisionRequestBuilder
    agent_events: AgentEvents
    deferred: DeferredConversation | None
    answer_result: DirectAnswerResult
    tools: SessionTools
    prompts: PromptCatalog
    action_diagnostics_reveal_field_names: bool
    delivery: FinalDelivery

    def advance(
        self, work: TurnProgress, trace: InteractionTrace,
    ) -> ConversationTurnView | FinalMessage | SealedToolBatch | None:
        rejected: list[ToolCallInterval] = []
        result = self._decide(work, trace, rejected)
        if isinstance(result, ConversationTurnView):
            return result
        decision, response, composition, feedback = result
        latest = self.journal.get(work.turn_id)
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
            return self._decide_initial_or_resume(work, trace, rejected_intervals)
        except ConversationFailure as failure:
            self.agent_events.request_failed(trace, failure.reason_code)
            if failure.reason_code != "provider_context_overflow" or failure.operation != "agent_interaction_turn":
                raise
            retry = self._prepare_overflow_replacement(work, trace)
            if retry is None:
                raise
        original, projected, prepared = retry
        try:
            return self._decide_once(projected.request, projected.composition, history=projected.history,
                run_ref=run_ref, usage=work.usage, rejected_intervals=rejected_intervals,
                prepared=prepared, replaces=original)
        except ConversationFailure as failure:
            self.agent_events.request_failed(trace, failure.reason_code)
            raise

    def _prepare_overflow_replacement(self, work: TurnProgress, trace: InteractionTrace):
        run_ref, source_platform = trace.turn_id, trace.source_platform
        trace = self.journal.get(run_ref)
        original = trace.pending_main_decision
        if (original is None or original.replaces_invocation_id is not None or original.active_response_refs
                or original.history is None or not self.agent_events.can_recover_overflow or not original.attempts):
            return None
        failure = original.terminal_provider_failure
        capacity = next((attempt.capacity for attempt in original.attempts
                         if failure is not None and attempt.attempt_id == failure.attempt_id), None)
        if capacity is None:
            return None
        catalog = self.calls.session_model_catalog
        binding = original.step_binding
        prepared = None
        if catalog is not None and binding is not None and binding.selection is not None:
            try:
                prepared = catalog.prepare(binding.selection, principal=trace.principal,
                                           expected_transport_id=binding.transport_id)
            except ModelSelectionUnavailable as error:
                raise self.calls.model_selection_failure(error) from error
        client = prepared if prepared is not None else self.calls.model_client
        frozen = self.calls.model_journal_call(original.operation, self.calls.model_invocations.model_request, run_ref, original).restore(BaseModel)

        def build(*, history_reader=None, refresh_inputs=False):
            current = self.journal.get(run_ref)
            request, composition, sources, history, prunes = self.decision_requests.build_decision_request(
                run_ref=run_ref, messages=trace.messages, inputs=current.inputs[:original.input_start],
                usage=current.usage, turn_index=work.usage.model_turns, todo=work.todo,
                capabilities=self.task.effective_capabilities(run_ref=run_ref, source_platform=source_platform),
                history_reader=history_reader)
            if request.action_definitions != frozen.action_definitions:
                raise ConversationOperationConflict("窗口恢复无法保留本步骤绑定的工具")
            request = replace(frozen, messages=request.messages, model_history=request.model_history,
                context_projection_ref=request.context_projection_ref)
            return LoopDecisionProjection(request, composition, sources, history, prunes)

        try:
            projected = self.agent_events.recover(OverflowRecovery(
                run_ref, build, client.measure_capacity, capacity.estimated_input_tokens, original.history.activation_digest))
        except (OSError, ValueError, ModelCapacityRefused, ConversationOperationConflict, ConversationFailure) as error:
            if isinstance(error, ConversationFailure) and error.failure_stage == "application_persistence":
                raise
            log_event(_LOGGER, logging.WARNING, "conversation.context_recovery_unsuccessful",
                      turn_id=run_ref, invocation_id=original.invocation_id, error_type=type(error).__name__)
            return None
        return (original, projected, prepared) if projected is not None else None

    def _decide_initial_or_resume(self, work: TurnProgress, trace: InteractionTrace,
                                  rejected_intervals: list[ToolCallInterval]):
        run_ref, source_platform = trace.turn_id, trace.source_platform
        trace = self.journal.get(run_ref)
        pending = trace.pending_main_decision
        if pending is not None:
            if pending.terminal_provider_failure is not None:
                failure = ModelInvocationUnavailable(pending.operation, pending.terminal_provider_failure,
                    provider_response_complete=bool(pending.active_response_refs), stop_reason=pending.retry_stop_reason)
                raise self.calls.model_failure(failure, message="", failure_stage="provider_request",
                                          component="conversation_interaction_loop")
            if pending.history is None or pending.prepared_composition is None:
                raise ConversationOperationConflict("已登记主模型调用缺少冻结上下文")
            original = self.calls.model_journal_call(pending.operation, self.calls.model_invocations.model_request, run_ref, pending)
            return self._decide_once(original.restore(BaseModel), pending.prepared_composition, history=pending.history,
                run_ref=run_ref, usage=work.usage, rejected_intervals=rejected_intervals)
        catalog = self.calls.session_model_catalog
        prepared = None
        try:
            if trace.preparing_model_step is None:
                scope = ExecutionScope(principal=trace.principal, session_id=trace.session_id, turn_id=run_ref)
                default = catalog.default_selection(trace.principal) if catalog is not None else None
                identify = partial(catalog.transport_identity, principal=trace.principal) if catalog is not None else None
                trace = self.calls.model_journal_call("agent_interaction_turn", self.journal.begin_main_step,
                                                 scope, default, identify)
            if trace.final_message is not None:
                return self.delivery.recorded_turn_view(trace, todo_for_turn(trace, self.journal))
            step = trace.preparing_model_step
            if step is None:
                raise ConversationOperationConflict("模型准备没有已持久化的步骤身份")
            if catalog is not None and step.binding.selection is not None:
                prepared = catalog.prepare(step.binding.selection, principal=trace.principal,
                                           expected_transport_id=step.binding.transport_id)
        except ModelSelectionUnavailable as error:
            raise self.calls.model_selection_failure(error) from error
        client = prepared if prepared is not None else self.calls.model_client
        if client is None:
            raise ConversationFailure("当前步骤没有配置模型。", reason_code="model_not_configured",
                                      failure_stage="model_selection", operation="agent_interaction_turn")
        deferred = self.deferred.step(trace) if self.deferred is not None else None
        facts = self.journal.pending_context(trace)
        if facts:
            observations = tuple(ActionObservation(kind="context_evidence",
                action_id=f"injection:{canonical_digest(fact)}", status="succeeded", capability_id="injected_context",
                injected_context=fact) for fact in facts)
            deferred = (DeferredStep(deferred.parent, deferred.notices, (*deferred.inputs, *observations))
                        if deferred is not None else DeferredStep(result_owner(trace), (), observations))

        def current_runtime_inputs() -> tuple[CommittedUsage, EffectiveCapabilities]:
            return (self.journal.get(run_ref).usage,
                    self.task.effective_capabilities(run_ref=run_ref, source_platform=source_platform))

        usage = work.usage
        capabilities = self.task.effective_capabilities(run_ref=run_ref, source_platform=source_platform)

        def refresh() -> None:
            nonlocal usage, capabilities
            usage, capabilities = current_runtime_inputs()

        def build(*, history_reader: LoopHistoryReader | None = None,
                  refresh_inputs: bool = False) -> LoopDecisionProjection:
            cost, tools = current_runtime_inputs() if refresh_inputs else (usage, capabilities)
            inputs = (*work.inputs, *deferred.inputs) if deferred is not None else tuple(work.inputs)
            return LoopDecisionProjection(*self.decision_requests.build_decision_request(
                run_ref=run_ref, messages=trace.messages, capabilities=tools, inputs=inputs, usage=cost,
                turn_index=work.usage.model_turns, todo=work.todo, history_reader=history_reader,
            ))

        try:
            projected = self.agent_events.request(trace, RequestPreparation(run_ref, build, refresh, client.measure_capacity))
        except ModelCapacityRefused as error:
            raise self.calls.capacity_failure(error) from error
        return self._decide_once(projected.request, projected.composition, history=projected.history,
                                 run_ref=run_ref, usage=usage,
                                 deferred=deferred, rejected_intervals=rejected_intervals, prepared=prepared)

    def _decide_once(self, request, composition, *, history: InvocationHistoryBinding, run_ref, usage,
                     rejected_intervals: list[ToolCallInterval],
                     deferred: DeferredStep | None = None, prepared: PreparedModelCall | None = None, replaces=None):
        provider_protocol_error = None
        try:
            response = self.calls.generate_model(
                request, run_ref=run_ref, usage=usage, deferred=deferred, history=history, composition=composition,
                prepared=prepared, replaces=replaces, agent_events=self.agent_events)
        except StructuredOutputFailure as error:
            if error.response is None:
                raise
            response = error.response
            provider_protocol_error = error
        response_invocation_id = response.response_records[-1].invocation_id if response.response_records else None
        responded_steps = self.journal.get(run_ref).responded_steps
        response_record = next((record for record in reversed(responded_steps)
            if record.invocation_id == response_invocation_id), None)
        composition = composition.model_copy(update={
            "invocation_id": response_invocation_id,
            "turn_index": responded_steps.index(response_record) if response_record is not None else composition.turn_index,
            "input_tokens": response.input_tokens})
        bound_request = self.calls.model_invocations.model_request(run_ref, response_record) if response_record is not None else request
        step = ToolStep(bound_request.action_definitions, self.prompts)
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
                accepted = {item.call_id: item for item in response_record.dispositions}

                def bind_control(definition, call_id, payload):
                    if (effect := accepted.get(call_id)) is not None:
                        return ControlToolCall(call_id, definition.name, definition.control.handler_key,
                                               None, effect.operation == "exit_plan_mode")
                    return self.tools.handlers.bind_control(definition, call_id, payload)

                decision = decode_model_action_invocations(invocations, step.definitions,
                    tool_binder=step.bind, control_binder=bind_control,
                    prompts=self.prompts,
                    reveal_invalid_action_field_names=self.action_diagnostics_reveal_field_names)
            else:
                try:
                    decision = self.answer_result.decode_assistant_message(assistant)
                except ValueError as error:
                    return None, response, composition, DecisionFeedback(
                        action_id="assistant_message", reason_code="answer_result_payload_invalid",
                        message=str(error), repairable_fields=("content",),
                        required_repair=self.prompts.render('conversation.service.answer_result_repair'))
            if isinstance(decision, AnswerResultInvocation):
                try:
                    decision = self.answer_result.decode_operation(decision)
                except ValueError as error:
                    return None, response, composition, DecisionFeedback(
                        action_id=response.action_invocations[0].call_id, reason_code="answer_result_payload_invalid",
                        message=str(error), repairable_fields=("arguments",),
                        required_repair=self.prompts.render('conversation.service.final_operation_repair'))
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
                exc, response.action_invocations, prompts=self.prompts,
                available_actions=tuple(action.name for action in bound_request.action_definitions))
            if response_record is not None and response_record.assistant is not None:
                controls = {item.name for item in step.definitions if item.kind != "tool" or item.control is not None}
                native_calls = response_record.assistant.payload.get("tool_calls") or ()
                rejected_intervals.extend(ToolCallInterval.settle_batch(
                    (call["id"] for call in native_calls if not isinstance(call.get("function"), dict)
                     or not isinstance(call["function"].get("name"), str) or call["function"]["name"] not in controls),
                    decode_started))
                if response_record.assistant.call_ids:
                    feedback = feedback.before_dispatch(batch=response_record.assistant.call_ids)
            return None, response, composition, feedback
        return decision, response, composition, None
