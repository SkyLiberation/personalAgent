"""Bash operations on a single conversation revision."""
from collections.abc import Callable
from hashlib import sha256

from personal_agent.application.bash_execution.models import (
    BashExecutionAuthorization,
    BashExecutionCommand,
    BashExecutionFact,
    BashExecutionReceipt,
    BashJournalView,
    BashWorkspaceFile,
)
from personal_agent.application.bash_execution.ports import BashBackgroundJobPort
from personal_agent.kernel.contracts.scope import ExecutionScope

from .bash_authorization import delegated_bash_parent, require_bash_authorization
from .execution_time import deadline_elapsed, execution_budget
from .errors import ConversationOperationConflict
from .models import (
    DelegatedTurnSource,
    InteractionTrace,
)
from .ports import ConversationRevisionStore
from .records import AcceptedBashToolRequest
from .records.bash import job_charges
from personal_agent.plugins.core.tools.admission import accepted_tool_request, require_unrestricted_execution
from .workspace_records import task_workspace_access


class BashExecutionRecords:
    def __init__(self, journal: ConversationRevisionStore, *, authorization: BashExecutionAuthorization | None,
                 jobs: BashBackgroundJobPort | None = None) -> None:
        self._journal = journal
        self._authorization = authorization
        self._jobs = jobs

    def _check_new_dispatch(self, trace: InteractionTrace, accepted: AcceptedBashToolRequest) -> None:
        require_unrestricted_execution(trace)
        if isinstance(source := trace.input_source, DelegatedTurnSource):
            if (accepted.arguments.run_in_background or deadline_elapsed(trace.run_deadline_at)
                    or delegated_bash_parent(source, self._authorization, self._journal) is None):
                raise PermissionError("原父任务或当前激活不再授权此 Bash 操作")
            require_bash_authorization(trace, self._authorization, self._journal)

    def load_bash_execution(
        self, *, execution_scope: ExecutionScope, action_id: str, request_digest: str,
        retain_task_workspace: bool = False,
    ) -> BashJournalView:
        trace = self._journal.get(execution_scope.turn_id)
        if (trace is None or trace.principal != execution_scope.principal
                or trace.session_id != execution_scope.session_id):
            raise PermissionError("Bash journal scope mismatch")
        accepted = accepted_tool_request(trace, execution_scope, action_id, request_digest)
        if (not isinstance(accepted, AcceptedBashToolRequest)
                or trace.bash_profile_digest is None or trace.run_deadline_at is None
                or trace.max_execution_seconds is None):
            raise PermissionError("Bash execution is not authorized for this run")
        if accepted.execution is None and (accepted.command is None or accepted.command.background_parent is None):
            self._check_new_dispatch(trace, accepted)
        workspace = accepted.command.task_workspace if accepted.command is not None else (
            task_workspace_access(trace, self._journal) if retain_task_workspace else None
        )
        return BashJournalView(
            execution_scope=execution_scope, action_id=action_id,
            arguments=accepted.arguments, request_digest=request_digest,
            sandbox_policy=accepted.sandbox_policy,
            deployment_digest=trace.bash_profile_digest, workspace_files=accepted.workspace_files,
            run_deadline_at=trace.run_deadline_at,
            remaining_execution_seconds=execution_budget(trace, self._journal, deferred=job_charges(self._jobs)).remaining_seconds,
            command=accepted.command, execution=accepted.execution, receipt=accepted.receipt,
            task_workspace=workspace,
        )

    def _update_bash(
        self, scope: ExecutionScope, action_id: str,
        change: Callable[[InteractionTrace, AcceptedBashToolRequest], AcceptedBashToolRequest],
    ) -> None:
        def update(trace: InteractionTrace) -> InteractionTrace:
            accepted = accepted_tool_request(trace, scope, action_id)
            if not isinstance(accepted, AcceptedBashToolRequest):
                raise PermissionError("accepted request is not Bash execution")
            updated = change(trace, accepted)
            return trace.with_execution(updated)

        self._journal.update_execution(scope, update)

    def bind_bash_command(
        self, *, execution_scope: ExecutionScope, action_id: str,
        command: BashExecutionCommand,
    ) -> None:
        def bind(trace, accepted):
            if accepted.command is not None:
                if accepted.command != command:
                    raise ConversationOperationConflict("Bash command already differs")
                return accepted
            self._check_new_dispatch(trace, accepted)
            if (command.execution_scope != execution_scope or command.action_id != action_id
                    or command.request_digest != accepted.request_digest
                    or command.deployment_digest != trace.bash_profile_digest
                    or trace.run_deadline_at is None or command.deadline_at > trace.run_deadline_at):
                raise PermissionError("Bash command binding mismatch")
            workspace_files = tuple(BashWorkspaceFile(name=item.name, resource_ref=item.resource_ref) for item in command.inputs)
            if (workspace_files != accepted.workspace_files or command.workdir != accepted.arguments.workdir
                    or command.sandbox_policy != accepted.sandbox_policy
                    or (command.background_parent is not None) != accepted.arguments.run_in_background):
                raise PermissionError("Bash command changed the authorized workspace")
            if command.task_workspace is not None and command.task_workspace != task_workspace_access(trace, self._journal):
                raise PermissionError("Bash task workspace binding changed")
            code = accepted.arguments.command.encode("utf-8")
            if (command.program.content_digest != sha256(code).hexdigest()
                    or command.program.size_bytes != len(code)):
                raise PermissionError("Bash command changed accepted program")
            budget = execution_budget(trace, self._journal, deferred=job_charges(self._jobs))
            if budget.unsettled_action_ids:
                raise PermissionError("reconcile the pending execution before starting another")
            if command.reserved_seconds > budget.remaining_seconds:
                raise PermissionError("session execution allowance exhausted")
            return accepted.model_copy(update={"command": command, "workspace_files": ()})
        self._update_bash(execution_scope, action_id, bind)

    def record_bash_execution(
        self, *, execution_scope: ExecutionScope, action_id: str,
        fact: BashExecutionFact,
    ) -> None:
        def record(trace, accepted):
            if accepted.command is None:
                raise PermissionError("Bash execution requires its frozen command")
            if accepted.command.background_parent is not None:
                raise PermissionError("Background Bash execution facts belong to the durable job")
            if fact.status == "dispatching" and accepted.execution is None:
                self._check_new_dispatch(trace, accepted)
            if (accepted.execution is not None
                    and accepted.execution.status not in {"dispatching", "unknown"}):
                if accepted.execution != fact:
                    raise ConversationOperationConflict("Bash terminal cannot change")
                return accepted
            return accepted.model_copy(update={"execution": fact})
        self._update_bash(execution_scope, action_id, record)

    def record_bash_result(
        self, *, execution_scope: ExecutionScope, action_id: str,
        receipt: BashExecutionReceipt,
    ) -> None:
        def record(trace, accepted):
            command, fact = accepted.command, accepted.execution
            if (command is None or command.background_parent is not None or fact is None or receipt.action_id != action_id
                    or receipt.command_digest != command.command_digest
                    or receipt.program_ref != command.program.resource_ref
                    or receipt.process_exit_code != fact.process_exit_code
                    or receipt.elapsed_seconds != fact.elapsed_seconds
                    or receipt.limits != command.limits):
                raise PermissionError("Bash receipt is not bound to actual execution")
            protocol_failure = fact.status == "succeeded" and (
                receipt.status == "invalid_output" or (
                    receipt.status == "failed" and receipt.error_code == "output_unavailable"
                    and receipt.stdout_ref is None and receipt.stderr_ref is None
                )
            )
            if receipt.status != fact.status and not protocol_failure:
                raise ValueError("Bash receipt contradicts process status")
            refs = (receipt.program_ref, receipt.input_manifest_ref,
                    *((receipt.stdout_ref,) if receipt.stdout_ref else ()),
                    *((receipt.stderr_ref,) if receipt.stderr_ref else ()))
            if any(ref.owner != execution_scope.principal or ref.resource_type != "artifact"
                   for ref in refs):
                raise PermissionError("Bash output reference scope mismatch")
            if accepted.receipt is not None and accepted.receipt.status != "unknown":
                if accepted.receipt != receipt:
                    raise ConversationOperationConflict("Bash receipt already differs")
                return accepted
            return accepted.model_copy(update={"receipt": receipt})
        self._update_bash(execution_scope, action_id, record)
