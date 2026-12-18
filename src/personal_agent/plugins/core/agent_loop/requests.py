"""Prepare a fresh step, restore its frozen request, or rebuild only history after overflow."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace

from pydantic import BaseModel

from personal_agent.application.conversation.deferred_results import result_owner
from personal_agent.application.conversation.deferred_runtime import (
    DeferredConversation,
    DeferredStep,
)
from personal_agent.application.conversation.errors import (
    ConversationFailure,
    ConversationOperationConflict,
)
from personal_agent.application.conversation.final_delivery import FinalDelivery
from personal_agent.application.conversation.history_models import (
    InvocationHistoryBinding,
)
from personal_agent.application.conversation.model_history import LoopHistoryReader
from personal_agent.application.conversation.models import (
    ActionObservation,
    CommittedUsage,
    ConversationTurnView,
    EffectiveCapabilities,
    InteractionTrace,
    ModelDecisionRecord,
    TurnContextComposition,
)
from personal_agent.application.conversation.request_hooks import (
    LoopDecisionProjection,
    OverflowRecovery,
    RequestPreparation,
)
from personal_agent.capabilities.contracts.model import (
    ModelCapacityRefused,
    ModelInvocationUnavailable,
    PreparedModelCall,
    StructuredModelRequest,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.logging_utils import log_event
from personal_agent.plugins.core.agent.events import AgentEvents
from personal_agent.plugins.core.session_data.operations import SessionInputs
from personal_agent.plugins.core.system_prompt.assembly import DriverPrompt
from personal_agent.plugins.core.tools.session_tools import SessionTools

from .decision_request import DecisionRequestBuilder
from .model_calls import ModelCalls
from .step_settlement import TurnProgress

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PreparedStep:
    """One dispatch. Only a fresh step may bind new deferred inputs."""

    request: StructuredModelRequest[BaseModel]
    composition: TurnContextComposition
    history: InvocationHistoryBinding
    prepared: PreparedModelCall | None = None
    deferred: DeferredStep | None = None
    replaces: ModelDecisionRecord | None = None


@dataclass(frozen=True, slots=True)
class LoopRequests:
    inputs: SessionInputs
    calls: ModelCalls
    tools: SessionTools
    builder: DecisionRequestBuilder
    prompt: DriverPrompt
    events: AgentEvents
    deferred: DeferredConversation | None
    delivery: FinalDelivery

    def prepare(self, work: TurnProgress) -> PreparedStep | ConversationTurnView:
        run_ref = work.turn_id
        trace = self.calls.journal.get(run_ref)
        pending = trace.pending_main_decision
        if pending is not None:
            if pending.terminal_provider_failure is not None:
                failure = ModelInvocationUnavailable(pending.operation, pending.terminal_provider_failure,
                    provider_response_complete=bool(pending.active_response_refs), stop_reason=pending.retry_stop_reason)
                raise self.calls.model_failure(
                    failure, message="", failure_stage="provider_request", component="conversation_interaction_loop",
                )
            if pending.history is None or pending.prepared_composition is None:
                raise ConversationOperationConflict("已登记主模型调用缺少冻结上下文")
            request = self.calls.restore_request(run_ref, pending)
            return PreparedStep(request, pending.prepared_composition, pending.history)

        return self._fresh(work, trace)

    def _fresh(self, work: TurnProgress, trace: InteractionTrace) -> PreparedStep | ConversationTurnView:
        run_ref, source_platform = trace.turn_id, trace.source_platform
        trace = self.calls.begin_step(trace)
        if trace.final_message is not None:
            return self.delivery.recorded_turn_view(trace)
        step = trace.preparing_model_step
        if step is None:
            raise ConversationOperationConflict("模型准备没有已持久化的步骤身份")
        prepared = self.calls.prepare(trace, step.binding)
        deferred = self.deferred.step(trace) if self.deferred is not None else None
        facts = self.inputs.pending_context(trace)
        if facts:
            observations = tuple(ActionObservation(kind="context_evidence",
                action_id=f"injection:{canonical_digest(fact)}", status="succeeded", capability_id="injected_context",
                injected_context=fact) for fact in facts)
            deferred = (DeferredStep(deferred.parent, deferred.notices, (*deferred.inputs, *observations))
                        if deferred is not None else DeferredStep(result_owner(trace), (), observations))

        def current_runtime_inputs() -> tuple[CommittedUsage, EffectiveCapabilities]:
            return (self.calls.journal.get(run_ref).usage,
                    self.tools.effective_capabilities(run_ref=run_ref, source_platform=source_platform))

        prompt = self.prompt.capture(trace)
        usage = work.usage
        capabilities = self.tools.effective_capabilities(run_ref=run_ref, source_platform=source_platform)

        def refresh() -> None:
            nonlocal usage, capabilities
            usage, capabilities = current_runtime_inputs()

        def build(*, history_reader: LoopHistoryReader | None = None,
                  refresh_inputs: bool = False) -> LoopDecisionProjection:
            cost, tools = current_runtime_inputs() if refresh_inputs else (usage, capabilities)
            inputs = (*work.inputs, *deferred.inputs) if deferred is not None else tuple(work.inputs)
            return LoopDecisionProjection(*self.builder.build_decision_request(
                prompt=prompt, run_ref=run_ref, messages=trace.messages, capabilities=tools, inputs=inputs, usage=cost,
                turn_index=work.usage.model_turns, history_reader=history_reader,
            ))

        try:
            projected = self.events.request(trace, RequestPreparation(run_ref, build, refresh, prepared.measure_capacity))
        except ModelCapacityRefused as error:
            raise self.calls.capacity_failure(error) from error
        return PreparedStep(
            projected.request, projected.composition, projected.history, deferred=deferred, prepared=prepared,
        )

    def replace_overflow(self, work: TurnProgress, trace: InteractionTrace) -> PreparedStep | None:
        run_ref, source_platform = trace.turn_id, trace.source_platform
        trace = self.calls.journal.get(run_ref)
        original = trace.pending_main_decision
        if (original is None or original.replaces_invocation_id is not None or original.active_response_refs
                or original.history is None or not self.events.can_recover_overflow or not original.attempts):
            return None
        failure = original.terminal_provider_failure
        capacity = next((attempt.capacity for attempt in original.attempts
                         if failure is not None and attempt.attempt_id == failure.attempt_id), None)
        if capacity is None:
            return None
        prepared = self.calls.prepare(trace, original.step_binding)
        frozen = self.calls.restore_request(run_ref, original)

        def build(*, history_reader: LoopHistoryReader | None = None,
                  refresh_inputs: bool = False) -> LoopDecisionProjection:
            current = self.calls.journal.get(run_ref)
            request, composition, sources, history, prunes = self.builder.build_decision_request(
                prompt=prompt, run_ref=run_ref, messages=trace.messages, inputs=current.inputs[:original.input_start],
                usage=current.usage, turn_index=work.usage.model_turns,
                capabilities=self.tools.effective_capabilities(run_ref=run_ref, source_platform=source_platform),
                history_reader=history_reader)
            if request.action_definitions != frozen.action_definitions:
                raise ConversationOperationConflict("窗口恢复无法保留本步骤绑定的工具")
            request = replace(frozen, version=request.version, messages=request.messages, model_history=request.model_history,
                context_projection_ref=request.context_projection_ref)
            return LoopDecisionProjection(request, composition, sources, history, prunes)

        try:
            prompt = self.prompt.recover(trace, frozen)
            projected = self.events.recover(OverflowRecovery(
                run_ref, build, prepared.measure_capacity, capacity.estimated_input_tokens, original.history.activation_digest))
        except (OSError, ValueError, ModelCapacityRefused, ConversationOperationConflict, ConversationFailure) as error:
            if isinstance(error, ConversationFailure) and error.failure_stage == "application_persistence":
                raise
            log_event(_LOGGER, logging.WARNING, "conversation.context_recovery_unsuccessful",
                      turn_id=run_ref, invocation_id=original.invocation_id, error_type=type(error).__name__)
            return None
        if projected is None:
            return None
        return PreparedStep(
            projected.request, projected.composition, projected.history,
            prepared=prepared, replaces=original,
        )
