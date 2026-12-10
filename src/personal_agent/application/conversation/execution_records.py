"""Record tool-specific execution facts in the owning conversation revision."""
from collections.abc import Callable
from hashlib import sha256

from personal_agent.application.artifacts.models import ArtifactWriteReceipt
from personal_agent.application.bash_execution.models import (
    BashExecutionAuthorization, BashExecutionCommand, BashExecutionFact, BashExecutionReceipt, BashJournalView,
    BashWorkspaceFile,
)
from personal_agent.application.bash_execution.ports import BashBackgroundJobPort
from personal_agent.application.retrieval_experiment.models import (
    ExperimentActionReceipt, ExperimentCommand, ExperimentExecutionFact, ExperimentJournalView, ExperimentRecord,
)
from personal_agent.application.workspace.files import (
    WORKSPACE_EDIT, WorkspaceEditCommand, WorkspaceEditReceipt, WorkspaceFileTarget,
)
from personal_agent.application.workspace.sandbox import TaskWorkspaceAccess
from personal_agent.kernel.contracts.scope import ExecutionScope

from .analysis_tasks import TaskHistorySource, task_traces
from .artifact_sources import trace_resource_refs
from .bash_authorization import delegated_bash_parent, require_bash_authorization
from .budget import deadline_elapsed, execution_budget
from .errors import ConversationOperationConflict
from .model_history import prior_analysis_turns
from .models import (
    AcceptedArtifactToolRequest, AcceptedBashToolRequest, AcceptedExperimentToolRequest, ActionObservation,
    AcceptedWorkspaceEditToolRequest, DelegatedTurnSource, InteractionTrace, MCPWriteDispatch,
)
from .ports import ConversationRevisionStore
from .tool_admission import accepted_tool_request, check_tool_binding


def task_workspace_access(trace: InteractionTrace, history: TaskHistorySource) -> TaskWorkspaceAccess:
    predecessors = tuple(item.turn_id for item in prior_analysis_turns(trace, task_traces(trace, history)))
    return TaskWorkspaceAccess(task_id=f"session:{trace.session_id}", predecessor_turn_ids=predecessors)


class WorkspaceEditExecutionRecords:
    def __init__(self, journal: ConversationRevisionStore) -> None:
        self._journal = journal

    @staticmethod
    def accepted(trace: InteractionTrace, scope: ExecutionScope, request_digest: str | None = None) -> AcceptedWorkspaceEditToolRequest:
        if scope.task_id is None:
            raise PermissionError("工作区编辑需要明确的调用标识。")
        request = accepted_tool_request(trace, scope, scope.task_id, request_digest)
        if not isinstance(request, AcceptedWorkspaceEditToolRequest):
            raise PermissionError("当前请求未获得工作区编辑授权。")
        return request

    def begin(self, command: WorkspaceEditCommand) -> bool:
        started = False

        def claim(trace: InteractionTrace, accepted: AcceptedWorkspaceEditToolRequest) -> AcceptedWorkspaceEditToolRequest:
            nonlocal started
            if accepted.command is not None or accepted.failure is not None:
                return accepted
            check_tool_binding(trace, accepted)
            if (command.request_digest != accepted.request_digest or command.policy != accepted.sandbox_policy
                    or command.edit != accepted.arguments or command.target != WorkspaceFileTarget.resolve(
                        accepted.arguments.file_path, accepted.sandbox_policy, write=True,
                    )):
                raise PermissionError("工作区命令与原始编辑请求不同。")
            started = True
            return accepted.model_copy(update={"command": command})

        self._update(command.scope, claim)
        return started

    def settle(self, scope: ExecutionScope, receipt: WorkspaceEditReceipt) -> None:
        def finish(_trace: InteractionTrace, accepted: AcceptedWorkspaceEditToolRequest) -> AcceptedWorkspaceEditToolRequest:
            if accepted.command is None or receipt.command_digest != accepted.command.digest:
                raise PermissionError("工作区回执与原始编辑命令不同。")
            if accepted.receipt is not None:
                if accepted.receipt != receipt:
                    raise ConversationOperationConflict("工作区编辑回执已经提交。")
                return accepted
            return accepted.model_copy(update={"receipt": receipt})

        self._update(scope, finish)

    def reject(self, scope: ExecutionScope, failure: ActionObservation) -> None:
        def finish(_trace: InteractionTrace, accepted: AcceptedWorkspaceEditToolRequest) -> AcceptedWorkspaceEditToolRequest:
            if accepted.command is not None or accepted.failure is not None:
                return accepted
            if (failure.action_id, failure.capability_id, failure.status) != (scope.task_id, WORKSPACE_EDIT, "failed"):
                raise ValueError("工作区拒绝结果与原工具调用不同。")
            return accepted.model_copy(update={"failure": failure})

        self._update(scope, finish)

    def _update(
        self, scope: ExecutionScope,
        change: Callable[[InteractionTrace, AcceptedWorkspaceEditToolRequest], AcceptedWorkspaceEditToolRequest],
    ) -> None:
        def update(trace: InteractionTrace) -> InteractionTrace:
            accepted = self.accepted(trace, scope)
            result = change(trace, accepted)
            if result == accepted:
                return trace
            return trace.model_copy(update={
                "revision": trace.revision + 1,
                "accepted_tool_requests": tuple(
                    result if item.action_id == accepted.action_id else item for item in trace.accepted_tool_requests
                ),
            })

        self._journal.update(scope, update)


class BashExecutionRecords:
    def __init__(self, journal: ConversationRevisionStore, *, authorization: BashExecutionAuthorization | None,
                 jobs: BashBackgroundJobPort | None = None) -> None:
        self._journal = journal
        self._authorization = authorization
        self._jobs = jobs

    def _check_new_dispatch(self, trace: InteractionTrace, accepted: AcceptedBashToolRequest) -> None:
        check_tool_binding(trace, accepted)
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
            remaining_execution_seconds=execution_budget(trace, self._journal, bash_jobs=self._jobs).remaining_seconds,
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
            if updated == accepted:
                return trace
            return trace.model_copy(update={
                "revision": trace.revision + 1,
                "accepted_tool_requests": tuple(
                    updated if item.action_id == action_id else item
                    for item in trace.accepted_tool_requests
                ),
            })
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
            budget = execution_budget(trace, self._journal, bash_jobs=self._jobs)
            if budget.unsettled_action_ids:
                raise PermissionError("reconcile the pending execution before starting another")
            if command.reserved_seconds > budget.remaining_seconds:
                raise PermissionError("shared execution allowance exhausted")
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
            records=trace.experiment_records,
        )

    def _update_experiment(
        self, scope: ExecutionScope, action_id: str,
        change: Callable[[InteractionTrace, AcceptedExperimentToolRequest, ExperimentRecord], ExperimentRecord],
    ) -> None:
        def update(latest: InteractionTrace) -> InteractionTrace:
            accepted = accepted_tool_request(latest, scope, action_id)
            if not isinstance(accepted, AcceptedExperimentToolRequest):
                raise PermissionError("accepted request is not an experiment")
            previous = next(
                (
                    item
                    for item in latest.experiment_records
                    if item.action_id == action_id
                ),
                ExperimentRecord(
                    action_id=action_id, request_digest=accepted.request_digest
                ),
            )
            updated = change(latest, accepted, previous)
            if updated == previous and previous in latest.experiment_records:
                return latest
            records = tuple(
                item
                for item in latest.experiment_records
                if item.action_id != action_id
            ) + (updated,)
            return latest.model_copy(
                update={"revision": latest.revision + 1, "experiment_records": records}
            )

        self._journal.update(scope, update)

    def bind_command(
        self,
        *,
        execution_scope: ExecutionScope,
        action_id: str,
        command: ExperimentCommand,
    ) -> None:
        def bind(trace, accepted, previous):
            if previous.command is not None:
                if previous.command != command:
                    raise ConversationOperationConflict(
                        "experiment command already differs"
                    )
                return previous
            check_tool_binding(trace, accepted)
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
            return previous.model_copy(update={"command": command})

        self._update_experiment(execution_scope, action_id, bind)

    def record_execution(
        self,
        *,
        execution_scope: ExecutionScope,
        action_id: str,
        fact: ExperimentExecutionFact,
    ) -> None:
        def record(trace, accepted, previous):
            if previous.command is None:
                raise PermissionError("execution requires its accepted command")
            if previous.execution is not None and previous.execution.status not in {
                "dispatching",
                "unknown",
            }:
                if previous.execution != fact:
                    raise ConversationOperationConflict(
                        "confirmed experiment terminal cannot change"
                    )
                return previous
            return previous.model_copy(update={"execution": fact})

        self._update_experiment(execution_scope, action_id, record)

    def record_result(
        self,
        *,
        execution_scope: ExecutionScope,
        action_id: str,
        receipt: ExperimentActionReceipt,
    ) -> None:
        def record(trace, accepted, previous):
            if receipt.operation != accepted.arguments.action.operation:
                raise ValueError("experiment receipt operation mismatch")
            if previous.receipt is not None and previous.receipt.status != "unknown":
                if previous.receipt != receipt:
                    raise ConversationOperationConflict(
                        "confirmed experiment receipt cannot change"
                    )
                return previous
            if receipt.operation != "freeze" and (
                previous.execution is None
                or previous.execution.status != receipt.status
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
            return previous.model_copy(update={"receipt": receipt})

        self._update_experiment(execution_scope, action_id, record)


def begin_mcp_write_dispatch(
    journal: ConversationRevisionStore, scope: ExecutionScope, dispatch: MCPWriteDispatch,
) -> bool:
    if scope.task_id != dispatch.action_id:
        raise ConversationOperationConflict("MCP write dispatch is bound to another action")
    registered = False

    def record(latest: InteractionTrace) -> InteractionTrace:
        nonlocal registered
        latest.require_tool_decision(dispatch.origin, dispatch.action_id)
        previous = latest.mcp_write_dispatches
        existing = next((item for item in previous if item.action_id == dispatch.action_id), None)
        if existing is not None:
            if existing != dispatch:
                raise ConversationOperationConflict("MCP write dispatch already has a different binding")
            return latest
        permitted = {"read_only"} if dispatch.read_only else set()
        if latest.execution_restrictions - permitted:
            raise PermissionError("当前轮次禁止执行此 MCP 操作")
        registered = True
        return latest.model_copy(update={
            "revision": latest.revision + 1,
            "mcp_write_dispatches": (*previous, dispatch),
        })

    journal.update(scope, record)
    return registered


def record_artifact_result(
    journal: ConversationRevisionStore,
    *,
    execution_scope: ExecutionScope,
    action_id: str,
    receipt: ArtifactWriteReceipt | None = None,
    failure: ActionObservation | None = None,
) -> None:
    def record(latest):
        accepted = accepted_tool_request(latest, execution_scope, action_id)
        if not isinstance(accepted, AcceptedArtifactToolRequest) or (
            receipt is None
        ) == (failure is None):
            raise ValueError(
                "Artifact result requires exactly one receipt or failure"
            )
        if accepted.receipt is not None or accepted.failure is not None:
            if accepted.receipt != receipt or accepted.failure != failure:
                raise ConversationOperationConflict(
                    "accepted Artifact outcome already differs"
                )
            return latest
        if receipt is not None and (
            receipt.resource_ref.owner != execution_scope.principal
            or receipt.resource_ref.resource_type != "artifact"
        ):
            raise PermissionError("Artifact receipt scope mismatch")
        if failure is not None and (
            failure.action_id != action_id
            or failure.status != "failed"
            or failure.capability_id != "write_artifact"
        ):
            raise ValueError("Artifact failure is not bound to the accepted action")
        updated = accepted.model_copy(
            update={"receipt": receipt, "failure": failure}
        )
        return latest.model_copy(
            update={
                "revision": latest.revision + 1,
                "accepted_tool_requests": tuple(
                    updated if item.action_id == action_id else item
                    for item in latest.accepted_tool_requests
                ),
            }
        )

    journal.update(execution_scope, record)
