from __future__ import annotations

from personal_agent.application.artifacts.models import ArtifactWriteReceipt
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.prompt_registry import PromptCatalog

from ..artifact_records import record_artifact_result
from personal_agent.plugins.core.tools.durable_tools import DurableToolPolicy, admission_fields
from ..models import ActionObservation, InteractionTrace
from ..ports import ConversationRevisionStore, InteractionArtifactPort
from ..records import AcceptedArtifactToolRequest, AcceptedToolRequest
from ..resource_projection import readable_resource_refs
from ..todo import TodoItemRef
from personal_agent.plugins.core.tools.admission import require_unrestricted_execution
from personal_agent.plugins.core.tools.requests import WriteArtifactArgs
from personal_agent.plugins.core.tools.step import ToolStepCall


class ArtifactWritePolicy(DurableToolPolicy):
    name = "write_artifact"

    def __init__(self, journal: ConversationRevisionStore,
                 prompts: PromptCatalog, artifact_port: InteractionArtifactPort) -> None:
        super().__init__(journal, prompts)
        self._artifact_port = artifact_port

    def prepare(self, call: ToolStepCall, todo_item: TodoItemRef | None) -> AcceptedArtifactToolRequest:
        args = WriteArtifactArgs.model_validate(call.action.arguments, context=self._prompts)
        return AcceptedArtifactToolRequest(**admission_fields(call, args, todo_item), arguments=args)

    def dispatch_rejection(self, trace: InteractionTrace, action_id: str) -> dict[str, object] | None:
        accepted = trace.accepted_request(action_id)
        if isinstance(accepted, AcceptedArtifactToolRequest) and accepted.receipt is None and accepted.failure is None:
            require_unrestricted_execution(trace)
        return super().dispatch_rejection(trace, action_id)

    def recover_observation(self, trace: InteractionTrace, request: AcceptedToolRequest) -> ActionObservation | None:
        if not isinstance(request, AcceptedArtifactToolRequest):
            raise TypeError("Artifact recovery requires its accepted request")
        if request.failure is not None:
            return request.failure
        receipt = request.receipt
        if receipt is None:
            receipt = self._artifact_port.recover_draft(
                execution_scope=request.execution_scope, tool_call_id=request.action_id,
                request=request.arguments.request, allowed_resource_refs=readable_resource_refs(trace, self._journal),
            )
            if receipt is not None:
                self._record_receipt(request.execution_scope, request.action_id, receipt)
        if receipt is None:
            return None
        return ActionObservation(
            kind="tool_result", action_id=request.action_id, capability_id=request.tool_name,
            status="succeeded", todo_item=request.todo_item,
            execution_request_digest=canonical_digest({
                "tool_name": request.tool_name, "arguments": request.arguments.model_dump(mode="json"),
            }),
            payload={"ok": True, "data": receipt.model_dump(mode="json"), "evidence": []},
        )

    def record_success(self, scope: ExecutionScope, action_id: str, result: dict[str, object]) -> None:
        self._record_receipt(scope, action_id, ArtifactWriteReceipt.model_validate(result["data"]))

    def _record_receipt(self, scope: ExecutionScope, action_id: str, receipt: ArtifactWriteReceipt) -> None:
        record_artifact_result(self._journal, execution_scope=scope, action_id=action_id, receipt=receipt)

    def record_failure(self, scope: ExecutionScope, observation: ActionObservation) -> None:
        record_artifact_result(self._journal, execution_scope=scope, action_id=observation.action_id, failure=observation)
