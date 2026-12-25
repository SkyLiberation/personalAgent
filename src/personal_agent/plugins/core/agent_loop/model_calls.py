"""Register, send and reconcile model calls under the active run limits."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace

from pydantic import BaseModel

from personal_agent.application.conversation.analysis_tasks import analysis_traces
from personal_agent.application.conversation.deferred_runtime import DeferredStep
from personal_agent.application.conversation.errors import (
    ConversationFailure,
    ConversationFailureStage,
    ConversationModelRetryWaiting,
    ConversationOperationConflict,
    ModelPredecessorResponseAvailable,
    provider_failure_message,
)
from personal_agent.application.conversation.history_models import (
    InvocationHistoryBinding,
)
from personal_agent.application.conversation.models import (
    InteractionTrace,
    ModelDecisionRecord,
    StepModelBinding,
    TurnContextComposition,
)
from personal_agent.application.conversation.resource_policy import ResourcePolicy
from personal_agent.capabilities.contracts.model import (
    ModelCapacityCheck,
    ModelCapacityRefused,
    ModelInvocationUnavailable,
    ModelSelectionUnavailable,
    PreparedModelCall,
    StructuredModelRequest,
    StructuredOutputFailure,
)
from personal_agent.capabilities.contracts.model_failure import ModelRetryPending
from personal_agent.capabilities.model_resolution import ModelInvocationDenied
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.logging_utils import log_event
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData
from personal_agent.plugins.core.session_data.model_invocations import (
    ConversationModelInvocations,
)
from personal_agent.plugins.llm.llm.driver_models import DriverModels

SERVICE_MODEL_CAPACITY_MISSING_TEXT = (
    'The execution configuration lacks a capacity profile matching the current model. This model '
    'call has not started.'
)

SERVICE_MODEL_CAPACITY_REFUSED_TEXT = (
    "The current model request exceeds its declared capacity boundary, or the deployment's "
    'capacity information does not match the actual request. This call was stopped.'
)

SERVICE_MODEL_JOURNAL_INCOMPLETE_TEXT = 'Model-call recording or recovery did not complete. Saved originals and actual usage are preserved.'

SERVICE_MODEL_RESPONSE_RECORD_INCOMPLETE_TEXT = 'The model response was not fully recorded. Saved originals and actual usage are preserved.'


_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ModelCalls:
    models: DriverModels
    journal: ReadonlySessionData
    model_invocations: ConversationModelInvocations
    runtime_checkpoint: Callable[[], None] | None
    resources: ResourcePolicy

    def begin_step(self, trace: InteractionTrace) -> InteractionTrace:
        if trace.preparing_model_step is not None:
            return trace
        try:
            return self._journal_call("agent_interaction_turn", self.models.begin_step, trace)
        except ModelSelectionUnavailable as error:
            raise self.model_selection_failure(error) from error

    def prepare(self, trace: InteractionTrace, binding: StepModelBinding | None) -> PreparedModelCall:
        """Measure and send with the same frozen transport, including overflow replacements."""
        try:
            return self.models.prepare(trace.principal, binding)
        except ModelSelectionUnavailable as error:
            raise self.model_selection_failure(error) from error

    def restore_request(self, run_ref: str, record: ModelDecisionRecord) -> StructuredModelRequest:
        stored = self._journal_call(record.operation, self.model_invocations.model_request, run_ref, record)
        return stored.restore(BaseModel)

    def record_model_usage(self, usage, response, *, model_turn=False, run_ref=None):
        if response.response_records:
            if not model_turn:
                return usage
            if run_ref is None:
                raise ConversationOperationConflict("主模型决策计数缺少运行绑定")
            invocation_id = response.response_records[-1].invocation_id
            for count, record in enumerate(self.journal.get(run_ref).responded_steps, start=1):
                if record.invocation_id == invocation_id:
                    return usage.model_copy(update={"model_turns": max(usage.model_turns, count)})
            raise ConversationOperationConflict("主模型决策计数缺少已存响应")
        total_tokens = response.total_tokens
        if total_tokens is None:
            total_tokens = (response.input_tokens or 0) + (response.output_tokens or 0)
        complete = (
            usage.provider_usage_complete
            and usage.model_calls is not None
            and usage.input_tokens is not None
            and usage.output_tokens is not None
            and response.input_tokens is not None
            and response.output_tokens is not None
        )
        return usage.model_copy(update={
            "provider_usage_complete": complete,
            "model_calls": usage.model_calls + 1 if complete else None,
            "model_turns": usage.model_turns + int(model_turn),
            "input_tokens": (
                usage.input_tokens + response.input_tokens
                if complete
                else None
            ),
            "output_tokens": (
                usage.output_tokens + response.output_tokens
                if complete
                else None
            ),
            "total_tokens": usage.total_tokens + total_tokens,
        })

    def recover_main(self, trace: InteractionTrace) -> InteractionTrace:
        return self._journal_call(
            "agent_interaction_turn", self.model_invocations.recover_model_response_originals, trace.turn_scope)

    def recover_model_costs(self, trace: InteractionTrace) -> InteractionTrace:
        """Reconcile immutable orphan receipts within the budget's existing scope."""
        for source in analysis_traces(trace, self.journal):
            if not any(a.dispatched and a.decode_status is None
                       and (a.failure is None or a.failure.reason == "unknown_result")
                       for call in source.model_decisions for a in call.attempts):
                continue
            scope = ExecutionScope(principal=source.principal, session_id=source.session_id, turn_id=source.turn_id)
            settled = self._journal_call("recover_model_costs",
                self.model_invocations.recover_model_response_originals, scope)
            if source.turn_id == trace.turn_id:
                trace = settled
        return trace

    def reconcile(self, trace: InteractionTrace) -> InteractionTrace:
        trace = self.recover_model_costs(trace)
        if self.runtime_checkpoint is not None:
            self.runtime_checkpoint()
        return trace

    def _before_send(self, scope: ExecutionScope, capacity: ModelCapacityCheck | None, *, main: bool) -> None:
        trace = self.reconcile(self.journal.get(scope.turn_id))
        self.resources.before_send(trace, trace.usage, main_step=main)
        if trace.bash_profile_digest is not None and capacity is None:
            raise ConversationFailure(
                SERVICE_MODEL_CAPACITY_MISSING_TEXT,
                reason_code="capacity_profile_mismatch", failure_stage="model_capacity",
            )

    def _journal_call(self, operation, callback, *args, **kwargs):
        """Classify IO at the model invocation recording boundary."""
        try:
            return callback(*args, **kwargs)
        except (OSError, ConversationOperationConflict) as error:
            raise ConversationFailure(SERVICE_MODEL_JOURNAL_INCOMPLETE_TEXT,
                reason_code="runtime_failure", failure_stage="application_persistence",
                operation=operation) from error

    def generate_model(self, request, *, run_ref, deferred: DeferredStep | None = None,
                        history: InvocationHistoryBinding | None = None, composition: TurnContextComposition | None = None,
                        prepared: PreparedModelCall | None = None, replaces=None):
        if request.consumer_key is None:
            request = replace(request, consumer_key=request.context_projection_ref)
        try:
            trace = self.journal.get(run_ref)
            scope = ExecutionScope(principal=trace.principal, turn_id=run_ref, session_id=trace.session_id)
            request, continuation = self._journal_call(request.operation, self.model_invocations.begin_model_invocation,
                scope, request, deferred=deferred, history=history, composition=composition, replaces=replaces)
            try:
                response = self.models.submit(
                    request, continuation, scope, prepared=prepared,
                    sink=self.model_invocations.recorder(scope, continuation.invocation_id),
                    before_send=lambda capacity, main: self._before_send(scope, capacity, main=main),
                )
            except ModelPredecessorResponseAvailable:
                return self.generate_model(request, run_ref=run_ref, history=history, composition=composition)
            except ModelRetryPending as waiting:
                saved = self._journal_call(request.operation, self.model_invocations.wait_for_retry,
                    scope, continuation.invocation_id, waiting.plan)
                if saved.pending_model_retry is None:
                    return self.generate_model(request, run_ref=run_ref, history=history, composition=composition)
                raise ConversationModelRetryWaiting(saved.pending_model_retry, run_ref, scope.session_id) from waiting
            except (ModelCapacityRefused, ModelInvocationUnavailable, ModelInvocationDenied,
                    ModelSelectionUnavailable, StructuredOutputFailure) as failure:
                self._journal_call(request.operation, self.model_invocations.finish_model_invocation, scope, continuation.invocation_id,
                    response=getattr(failure, "response", None), failure=failure)
                raise
            self._journal_call(request.operation, self.model_invocations.finish_model_invocation, scope, continuation.invocation_id, response=response)
            return response
        except ModelCapacityRefused as error:
            raise self.capacity_failure(error) from error
        except ModelSelectionUnavailable as error:
            raise self.model_selection_failure(error) from error
        except ModelInvocationDenied as error:
            raise ConversationFailure(error.denial.message, reason_code="model_selection_unavailable",
                failure_stage="model_selection", operation=request.operation) from error
        except ModelInvocationUnavailable as exc:
            raise self.model_failure(
                exc,
                message='The model request did not obtain a usable response.',
                failure_stage="provider_request",
                component=str(request.metadata.get("component", "conversation")),
            ) from exc
        except StructuredOutputFailure as exc:
            if request.kind == "tool_calling" and exc.response is not None:
                raise
            raise self.model_failure(
                exc,
                message='The model output does not satisfy the current interaction contract.',
                failure_stage=(
                    "provider_action_decode"
                    if request.kind == "tool_calling"
                    else "provider_structured_decode"
                ),
                component=str(request.metadata.get("component", "conversation")),
            ) from exc
        except Exception as error:
            if getattr(error, "model_response_recording_failed", False):
                raise ConversationFailure(SERVICE_MODEL_RESPONSE_RECORD_INCOMPLETE_TEXT,
                    reason_code="runtime_failure", failure_stage="application_persistence",
                    operation=request.operation) from error
            raise

    @staticmethod
    def model_selection_failure(error: ModelSelectionUnavailable) -> ConversationFailure:
        return ConversationFailure(str(error), reason_code="model_selection_unavailable",
                                   failure_stage="model_selection", operation="agent_interaction_turn")

    def capacity_failure(self, error: ModelCapacityRefused) -> ConversationFailure:
        return ConversationFailure(
            str(error) if error.reason_code == "history_exchange_unsupported"
            else SERVICE_MODEL_CAPACITY_REFUSED_TEXT,
            reason_code=error.reason_code, failure_stage="model_capacity", operation=error.operation,
            response=error.response, prior_responses=error.prior_responses,
        )

    @staticmethod
    def model_failure(
        error: ModelInvocationUnavailable | StructuredOutputFailure,
        *,
        message: str,
        failure_stage: ConversationFailureStage,
        component: str,
    ) -> ConversationFailure:
        if isinstance(error, ModelInvocationUnavailable):
            reason, public_message = provider_failure_message(error.failure.reason)
            unavailable = ConversationFailure(
                public_message,
                reason_code=reason,
                failure_stage=failure_stage,
                operation=error.operation,
                provider_host=error.provider_host,
                provider_status_code=error.status_code,
                provider_diagnostics=error.diagnostics,
                provider_response_complete=error.provider_response_complete,
                response=error.response,
                prior_responses=error.prior_responses,
            )
        else:
            unavailable = ConversationFailure(
                message,
                reason_code=error.reason_code,
                failure_stage=failure_stage,
                operation=error.operation,
                action_name=error.action_name,
                action_kind=error.action_kind,
                field_paths=error.field_paths,
                error_types=error.error_types,
                provider_response_complete=bool(error.response is not None or error.prior_responses),
                response=error.response,
                prior_responses=error.prior_responses,
            )
        ModelCalls._log_model_failure(
            unavailable,
            component=component,
        )
        return unavailable

    @staticmethod
    def _log_model_failure(
        error: ConversationFailure,
        *,
        component: str,
    ) -> None:
        log_event(
            _LOGGER,
            logging.WARNING,
            "conversation.model_failure",
            component=component,
            failure_stage=error.failure_stage,
            operation=error.operation,
            reason_code=error.reason_code,
            provider_host=error.provider_host,
            provider_status_code=error.provider_status_code,
            provider_response_complete=error.provider_response_complete or None,
            provider_diagnostics=(error.provider_diagnostics.model_dump(exclude_none=True)
                                  if error.provider_diagnostics else None),
            action_name=error.action_name,
            action_kind=error.action_kind,
            action_field_paths=error.field_paths or None,
            action_error_types=error.error_types or None,
        )
