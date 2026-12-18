"""Artifact operations on a single conversation revision."""

from personal_agent.application.artifacts.models import ArtifactWriteReceipt
from personal_agent.kernel.contracts.scope import ExecutionScope

from .errors import ConversationOperationConflict
from .models import ActionObservation
from .ports import ConversationRevisionStore
from .records import AcceptedArtifactToolRequest
from personal_agent.plugins.core.tools.admission import accepted_tool_request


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
        return latest.with_execution(updated)

    journal.update(execution_scope, record)
