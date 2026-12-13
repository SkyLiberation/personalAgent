"""Register, send and reconcile model calls under the shared budget."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from personal_agent.capabilities.events import CapabilityEvents, ModelGeneration, ToolCatalog
from personal_agent.application.bash_execution.models import BashExecutionAuthorization
from personal_agent.capabilities.contracts.model import (
    ModelCapacityRefused,
    ModelInvocationContinuation,
    ModelInvocationUnavailable,
    ModelSelectionUnavailable,
    PreparedModelCall,
    SessionModelCatalog,
    StructuredModelClient,
    StructuredModelRequest,
    StructuredModelResponse,
    StructuredOutputFailure,
)
from personal_agent.capabilities.contracts.model_failure import ModelRetryPending
from personal_agent.capabilities.model_resolution import ModelInvocationDenied
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.logging_utils import log_event
from personal_agent.kernel.prompt_registry import PromptCatalog

from .agent_events import AgentEvents
from .analysis_tasks import analysis_traces
from .bash_authorization import require_bash_authorization
from .budget import ConversationBudget, execution_budget
from .deferred_runtime import DeferredConversation, DeferredStep, parent_task
from .errors import (
    ConversationFailure,
    ConversationFailureStage,
    ConversationModelRetryWaiting,
    ConversationOperationConflict,
    ModelPredecessorResponseAvailable,
    provider_failure_message,
)
from .history_models import InvocationHistoryBinding
from .journal import InMemoryInteractionJournal
from .model_invocations import ConversationModelInvocations
from .models import (
    InteractionTrace,
    TurnContextComposition,
)

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ModelCalls:
    capability_events: CapabilityEvents
    journal: InMemoryInteractionJournal
    model_invocations: ConversationModelInvocations
    model_client: StructuredModelClient | None
    session_model_catalog: SessionModelCatalog | None
    runtime_checkpoint: Callable[[InteractionTrace], None] | None
    budget: ConversationBudget
    deferred: DeferredConversation | None
    prompts: PromptCatalog
    bash_authorization: BashExecutionAuthorization | None
    experiment_model_capacity_valid: bool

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
        return self.model_journal_call(
            "agent_interaction_turn", self.model_invocations.recover_model_response_originals, trace.turn_scope)

    def recover_model_costs(self, trace: InteractionTrace) -> InteractionTrace:
        """Reconcile immutable orphan receipts within the budget's existing scope."""
        for source in analysis_traces(trace, self.journal):
            if not any(a.dispatched and a.decode_status is None
                       and (a.failure is None or a.failure.reason == "unknown_result" or a.caller_timed_out)
                       for call in source.model_decisions for a in call.attempts):
                continue
            scope = ExecutionScope(principal=source.principal, session_id=source.session_id, turn_id=source.turn_id)
            settled = self.model_journal_call("recover_model_costs",
                self.model_invocations.recover_model_response_originals, scope)
            if source.turn_id == trace.turn_id:
                trace = settled
        return trace

    def admit_research_model_call(self, run_ref, usage, *, main_step: bool = False):
        trace = self.recover_model_costs(self.journal.get(run_ref))
        if usage.total_tokens < trace.usage.total_tokens:
            usage = usage.model_copy(update={"total_tokens": trace.usage.total_tokens})
        if self.runtime_checkpoint is not None:
            self.runtime_checkpoint(trace)
        if (self.deferred is not None and trace.job_result is None
                and (limits := self.journal.budget_limits(parent_task(trace))) is not None):
            charge = self.journal.budget_charge(parent_task(trace))
            if (usage.total_tokens + charge.tokens >= limits.max_total_tokens
                    or (main_step and usage.model_turns + charge.steps >= limits.max_steps)
                    or datetime.now(UTC) >= limits.deadline_at):
                raise ConversationFailure("当前任务已达到共享执行额度。", reason_code="deferred_root_budget_exhausted",
                                          failure_stage="application_budget")
        rejection = self.budget.model_send_rejection(trace, usage)
        if rejection is not None:
            message = ('conversation.service.model_deadline_exceeded' if rejection == "run_deadline_exceeded"
                       else 'conversation.service.model_budget_exhausted')
            raise ConversationFailure(
                self.prompts.render(message), reason_code=rejection, failure_stage="application_budget",
            )

        if trace.bash_profile_digest is None:
            return
        if trace.bash_authorization_digest is not None:
            require_bash_authorization(trace, self.bash_authorization, self.journal)
            if execution_budget(trace, self.journal).unsettled_action_ids:
                raise ConversationFailure(self.prompts.render('conversation.service.unsettled_execution'),
                    reason_code="dependency_unavailable", failure_stage="application_budget")
        if not self.experiment_model_capacity_valid:
            raise ConversationFailure(
                self.prompts.render('conversation.service.model_capacity_missing'),
                reason_code="capacity_profile_mismatch", failure_stage="model_capacity",
            )

    def model_journal_call(self, operation, callback, *args, **kwargs):
        """Classify IO at the model invocation recording boundary."""
        try:
            return callback(*args, **kwargs)
        except (OSError, ConversationOperationConflict) as error:
            raise ConversationFailure(self.prompts.render('conversation.service.model_journal_incomplete'),
                reason_code="runtime_failure", failure_stage="application_persistence",
                operation=operation) from error

    def generate_model(self, request, *, run_ref, usage, deferred: DeferredStep | None = None,
                        history: InvocationHistoryBinding | None = None, composition: TurnContextComposition | None = None,
                        prepared: PreparedModelCall | None = None, replaces=None, agent_events: AgentEvents | None = None):
        if request.consumer_key is None:
            request = replace(request, consumer_key=request.context_projection_ref)
        try:
            trace = self.journal.get(run_ref)
            scope = ExecutionScope(principal=trace.principal, turn_id=run_ref, session_id=trace.session_id)
            request, continuation = self.model_journal_call(request.operation, self.model_invocations.begin_model_invocation,
                scope, request, deferred=deferred, history=history, composition=composition, replaces=replaces)
            try:
                response = self._send_registered_model(request, continuation, scope, prepared, agent_events)
            except ModelPredecessorResponseAvailable:
                return self.generate_model(request, run_ref=run_ref, usage=usage, history=history,
                                               composition=composition, agent_events=agent_events)
            except ModelRetryPending as waiting:
                saved = self.model_journal_call(request.operation, self.model_invocations.wait_for_retry,
                    scope, continuation.invocation_id, waiting.plan)
                if saved.pending_model_retry is None:
                    return self.generate_model(request, run_ref=run_ref, usage=usage, history=history,
                                               composition=composition, agent_events=agent_events)
                raise ConversationModelRetryWaiting(saved.pending_model_retry, run_ref, scope.session_id) from waiting
            except (ModelCapacityRefused, ModelInvocationUnavailable, ModelInvocationDenied,
                    ModelSelectionUnavailable, StructuredOutputFailure) as failure:
                self.model_journal_call(request.operation, self.model_invocations.finish_model_invocation, scope, continuation.invocation_id,
                    response=getattr(failure, "response", None), failure=failure)
                raise
            self.model_journal_call(request.operation, self.model_invocations.finish_model_invocation, scope, continuation.invocation_id, response=response)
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
                message=self.prompts.render('conversation.service.model_request_failed'),
                failure_stage="provider_request",
                component=str(request.metadata.get("component", "conversation")),
            ) from exc
        except StructuredOutputFailure as exc:
            if request.kind == "tool_calling" and exc.response is not None:
                raise
            raise self.model_failure(
                exc,
                message=self.prompts.render('conversation.service.model_output_invalid'),
                failure_stage=(
                    "provider_action_decode"
                    if request.kind == "tool_calling"
                    else "provider_structured_decode"
                ),
                component=str(request.metadata.get("component", "conversation")),
            ) from exc
        except Exception as error:
            if getattr(error, "model_response_recording_failed", False):
                raise ConversationFailure(self.prompts.render('conversation.service.model_response_record_incomplete'),
                    reason_code="runtime_failure", failure_stage="application_persistence",
                    operation=request.operation) from error
            raise

    def _send_registered_model(
        self, request: StructuredModelRequest, continuation: ModelInvocationContinuation,
        scope: ExecutionScope, prepared: PreparedModelCall | None, agent_events: AgentEvents | None,
    ) -> StructuredModelResponse:
        main = request.operation == "agent_interaction_turn"
        catalog = self.session_model_catalog if main else None
        sink = self.model_invocations.recorder(scope, continuation.invocation_id)
        client = self.model_client
        if catalog is not None:
            record = self.journal.get(scope.turn_id).pending_main_decision
            if (record is None or record.invocation_id != continuation.invocation_id
                    or record.step_binding is None or record.step_binding.selection is None):
                raise ConversationOperationConflict("主模型派发缺少本步骤的固定选择")
            recovered = catalog.recover(request, continuation=continuation, response_sink=sink)
            if recovered is not None:
                return recovered
            client = prepared if prepared is not None else catalog.prepare(
                record.step_binding.selection, principal=scope.principal,
                expected_transport_id=record.step_binding.transport_id,
            )
        if client is None:
            raise ConversationFailure("当前调用没有配置模型。", reason_code="model_not_configured",
                                      failure_stage="model_selection", operation=request.operation)
        if main and agent_events is not None:
            tools = tuple((item.name, item.target_name) for item in request.action_definitions if item.kind == "tool")
            if agent_events.catalog_changed(scope, tools):
                self.capability_events.changed(ToolCatalog(scope, continuation.invocation_id, len(tools)))
            sink = replace(sink, first_delta=agent_events.stream(scope, continuation.invocation_id))
        return self.capability_events.invoke(
            ModelGeneration(scope, continuation.invocation_id, request.operation),
            lambda: client.generate(
                request, response_sink=sink, continuation=continuation,
                before_send=lambda: self.admit_research_model_call(
                    scope.turn_id, self.journal.get(scope.turn_id).usage, main_step=main),
            ),
        )

    @staticmethod
    def model_selection_failure(error: ModelSelectionUnavailable) -> ConversationFailure:
        return ConversationFailure(str(error), reason_code="model_selection_unavailable",
                                   failure_stage="model_selection", operation="agent_interaction_turn")

    def capacity_failure(self, error: ModelCapacityRefused) -> ConversationFailure:
        return ConversationFailure(
            str(error) if error.reason_code == "history_exchange_unsupported"
            else self.prompts.render('conversation.service.model_capacity_refused'),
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
