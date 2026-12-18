"""Workspace operations on a single conversation revision."""
from collections.abc import Callable

from personal_agent.application.workspace.files import (
    WORKSPACE_EDIT,
    WorkspaceEditCommand,
    WorkspaceEditReceipt,
    WorkspaceFileTarget,
)
from personal_agent.application.workspace.sandbox import TaskWorkspaceAccess
from personal_agent.kernel.contracts.scope import ExecutionScope

from .analysis_tasks import TaskHistorySource, task_traces
from .errors import ConversationOperationConflict
from .model_history import prior_analysis_turns
from .models import (
    ActionObservation,
    InteractionTrace,
)
from .ports import ConversationRevisionStore
from .records import AcceptedWorkspaceEditToolRequest
from personal_agent.plugins.core.tools.admission import accepted_tool_request, require_unrestricted_execution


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
            require_unrestricted_execution(trace)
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
            return trace.with_execution(result)

        self._journal.update(scope, update)
