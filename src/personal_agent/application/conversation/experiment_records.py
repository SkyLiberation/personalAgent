"""Experiment operations on a single conversation revision."""
from collections.abc import Callable

from personal_agent.application.retrieval_experiment.models import (
    ExperimentActionReceipt,
    ExperimentCommand,
    ExperimentExecutionFact,
    ExperimentJournalView,
)
from personal_agent.kernel.contracts.scope import ExecutionScope

from .artifact_sources import trace_resource_refs
from .execution_time import execution_budget
from .errors import ConversationOperationConflict
from .models import InteractionTrace
from .ports import ConversationRevisionStore
from .records import AcceptedExperimentToolRequest
from .records.experiment import experiment_records
from personal_agent.plugins.core.tools.admission import accepted_tool_request, require_unrestricted_execution


class ExperimentExecutionRecords:
    def __init__(self, journal: ConversationRevisionStore) -> None:
        self._journal = journal

    def load(
        self, *, execution_scope: ExecutionScope, action_id: str, request_digest: str
    ) -> ExperimentJournalView:
        trace = self._journal.get(execution_scope.turn_id)
        if (
            trace is None
            or trace.principal != execution_scope.principal
            or trace.session_id != execution_scope.session_id
        ):
            raise PermissionError("experiment journal scope mismatch")
        accepted = accepted_tool_request(trace, execution_scope, action_id, request_digest)
        if (
            not isinstance(accepted, AcceptedExperimentToolRequest)
            or trace.deployment_digest is None
            or trace.run_deadline_at is None
            or trace.max_execution_seconds is None
        ):
            raise PermissionError("experiment deployment is not bound to this run")
        budget = execution_budget(trace, self._journal)
        return ExperimentJournalView(
            execution_scope=execution_scope,
            action_id=action_id,
            action=accepted.arguments.action,
            request_digest=request_digest,
            deployment_digest=trace.deployment_digest,
            allowed_artifact_refs=trace_resource_refs(trace),
            run_deadline_at=trace.run_deadline_at,
            remaining_execution_seconds=budget.remaining_seconds,
            records=experiment_records(trace.accepted_tool_requests),
        )

    def _update_experiment(
        self, scope: ExecutionScope, action_id: str,
        change: Callable[[InteractionTrace, AcceptedExperimentToolRequest], AcceptedExperimentToolRequest],
    ) -> None:
        def update(latest: InteractionTrace) -> InteractionTrace:
            accepted = accepted_tool_request(latest, scope, action_id)
            if not isinstance(accepted, AcceptedExperimentToolRequest):
                raise PermissionError("accepted request is not an experiment")
            return latest.with_execution(change(latest, accepted))

        self._journal.update(scope, update)

    def bind_command(
        self,
        *,
        execution_scope: ExecutionScope,
        action_id: str,
        command: ExperimentCommand,
    ) -> None:
        def bind(trace, accepted):
            if accepted.command is not None:
                if accepted.command != command:
                    raise ConversationOperationConflict(
                        "experiment command already differs"
                    )
                return accepted
            require_unrestricted_execution(trace)
            if (
                command.execution_scope != execution_scope
                or command.action_id != action_id
                or command.request_digest != accepted.request_digest
                or command.deployment_digest != trace.deployment_digest
                or trace.run_deadline_at is None
                or command.deadline_at > trace.run_deadline_at
            ):
                raise PermissionError("experiment command binding mismatch")
            view = self.load(
                execution_scope=execution_scope,
                action_id=action_id,
                request_digest=accepted.request_digest,
            )
            if command.reserved_seconds > view.remaining_execution_seconds:
                raise PermissionError("experiment execution allowance exhausted")
            if any(item != action_id for item in execution_budget(trace, self._journal).unsettled_action_ids):
                raise PermissionError("reconcile the pending execution before starting another")
            return accepted.model_copy(update={"command": command})

        self._update_experiment(execution_scope, action_id, bind)

    def record_execution(
        self,
        *,
        execution_scope: ExecutionScope,
        action_id: str,
        fact: ExperimentExecutionFact,
    ) -> None:
        def record(trace, accepted):
            if accepted.command is None:
                raise PermissionError("execution requires its accepted command")
            if accepted.execution is not None and accepted.execution.status not in {
                "dispatching",
                "unknown",
            }:
                if accepted.execution != fact:
                    raise ConversationOperationConflict(
                        "confirmed experiment terminal cannot change"
                    )
                return accepted
            return accepted.model_copy(update={"execution": fact})

        self._update_experiment(execution_scope, action_id, record)

    def record_result(
        self,
        *,
        execution_scope: ExecutionScope,
        action_id: str,
        receipt: ExperimentActionReceipt,
    ) -> None:
        def record(trace, accepted):
            if receipt.operation != accepted.arguments.action.operation:
                raise ValueError("experiment receipt operation mismatch")
            if accepted.receipt is not None and accepted.receipt.status != "unknown":
                if accepted.receipt != receipt:
                    raise ConversationOperationConflict(
                        "confirmed experiment receipt cannot change"
                    )
                return accepted
            if receipt.operation != "freeze" and (
                accepted.execution is None
                or accepted.execution.status != receipt.status
            ):
                raise ValueError(
                    "experiment receipt does not match actual execution status"
                )
            refs = (
                *receipt.result_refs,
                *receipt.diagnostic_refs,
                *((receipt.frozen_ref,) if receipt.frozen_ref else ()),
            )
            if any(
                ref.owner != execution_scope.principal
                or ref.resource_type != "artifact"
                for ref in refs
            ):
                raise PermissionError(
                    "experiment receipt contains an unauthorized reference"
                )
            return accepted.model_copy(update={"receipt": receipt})

        self._update_experiment(execution_scope, action_id, record)
