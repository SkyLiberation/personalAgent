from __future__ import annotations

from personal_agent.application.text_edit import LiteralTextEdit
from personal_agent.application.workspace.files import WORKSPACE_EDIT, WORKSPACE_WRITE, WriteFileArguments
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import ExecutionScope

from ..execution_time import deadline_elapsed
from personal_agent.plugins.core.tools.durable_tools import DurableToolPolicy, admission_fields
from ..models import ActionObservation, InteractionTrace
from ..ports import ConversationRevisionStore
from ..records import AcceptedToolRequest, AcceptedWorkspaceMutation
from ..todo import TodoItemRef
from personal_agent.plugins.core.tools.step import ToolStepCall
from ..workspace_file_tools import WorkspaceFileContribution

WORKSPACE_FILE_DEADLINE_TEXT = 'The current turn has reached its deadline. A new workspace mutation cannot start.'


class WorkspaceMutationPolicy(DurableToolPolicy):

    def __init__(self, journal: ConversationRevisionStore,
                 files: WorkspaceFileContribution) -> None:
        super().__init__(journal)
        self._files = files

    def prepare(self, call: ToolStepCall, todo_item: TodoItemRef | None) -> AcceptedWorkspaceMutation:
        schema = WriteFileArguments if self.name == WORKSPACE_WRITE else LiteralTextEdit
        args = schema.model_validate(call.action.arguments)
        return AcceptedWorkspaceMutation(
            **admission_fields(call, args, todo_item), tool_name=self.name, arguments=args,
            sandbox_policy=self._files.mutation_policy(call.scope),
        )

    @staticmethod
    def _request(trace: InteractionTrace, action_id: str) -> AcceptedWorkspaceMutation | None:
        request = trace.accepted_request(action_id)
        return request if isinstance(request, AcceptedWorkspaceMutation) else None

    def dispatch_rejection(self, trace: InteractionTrace, action_id: str) -> dict[str, object] | None:
        request = self._request(trace, action_id)
        if request is not None and request.command is None and deadline_elapsed(trace.run_deadline_at):
            return {
                "ok": False, "error_kind": "permission", "data": None, "evidence": [],
                "error": WORKSPACE_FILE_DEADLINE_TEXT,
            }
        return None

    def recover_observation(self, trace: InteractionTrace, request: AcceptedToolRequest) -> ActionObservation | None:
        if not isinstance(request, AcceptedWorkspaceMutation):
            raise TypeError("workspace recovery requires its accepted request")
        if request.failure is not None:
            return request.failure
        receipt = self._files.recover(request)
        if receipt is None:
            return None
        payload = ({"ok": True, "data": receipt.result.model_dump(mode="json"), "evidence": []}
                   if receipt.result is not None else
                   {"ok": False, "error": receipt.error, "error_kind": receipt.error_kind, "evidence": []})
        return ActionObservation(
            kind="tool_result", action_id=request.action_id, capability_id=request.tool_name,
            todo_item=request.todo_item, status=receipt.status, evidence_eligible=receipt.status != "unknown",
            execution_request_digest=canonical_digest({
                "tool_name": request.tool_name, "arguments": request.arguments.model_dump(mode="json"),
            }),
            payload=payload,
        )

    def record_failure(self, scope: ExecutionScope, observation: ActionObservation) -> None:
        if observation.status == "failed":
            self._files.records.reject(scope, observation)


class WorkspaceEditPolicy(WorkspaceMutationPolicy):
    name = WORKSPACE_EDIT


class WorkspaceWritePolicy(WorkspaceMutationPolicy):
    name = WORKSPACE_WRITE
