"""Current readable references projected only from named committed facts."""

from collections.abc import Callable, Iterable
from personal_agent.application.artifacts.models import ArtifactResourceItem
from personal_agent.application.bash_execution.models import BashExecutionReceipt
from personal_agent.kernel.contracts.background import CompletionNotice
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from .models import (
    AcceptedBashToolRequest,
    ActionObservation,
    ArtifactSourceInput,
    InteractionInput,
    InteractionTrace,
)
from .source_reading import OffloadedSource


def input_resource_refs(inputs: Iterable[InteractionInput]) -> tuple[ResourceRef, ...]:
    refs: list[ResourceRef] = []
    for item in inputs:
        if isinstance(item, ArtifactSourceInput):
            refs.append(item.resource.resource_ref)
        elif isinstance(item, ActionObservation) and item.deferred_notice is not None:
            refs.extend(item.deferred_notice.resources)
        elif isinstance(item, ActionObservation) and item.job_output_notice is not None:
            refs.extend(item.job_output_notice.resources)
        elif isinstance(item, ActionObservation) and item.status == "succeeded":
            retrieval = item.payload.get("retrieval")
            if isinstance(retrieval, dict) and "resource_ref" in retrieval:
                refs.append(OffloadedSource.model_validate(retrieval).resource_ref)
    return tuple(dict.fromkeys(refs))


def delivered_deferred_artifact_refs(notices: tuple[CompletionNotice, ...]) -> tuple[ResourceRef, ...]:
    """Retain the latest child artifact for each declared output slot."""
    refs = [ref for notice in notices for ref in notice.resource_refs]
    latest_outputs = {
        output.slot: output.ref
        for notice in sorted(notices, key=lambda item: (item.source_order, item.version))
        for output in notice.outputs
    }
    return tuple(dict.fromkeys((*refs, *latest_outputs.values())))


def delivery_resource_items(principal: AuthenticatedPrincipal, notices: tuple[CompletionNotice, ...],
                            read: Callable[[ResourceRef], ArtifactResourceItem]) -> tuple[ArtifactResourceItem, ...]:
    resources = []
    for ref in delivered_deferred_artifact_refs(notices):
        if ref.resource_type != "artifact" or ref.owner != principal:
            continue
        try:
            resources.append(read(ref))
        except (FileNotFoundError, PermissionError, KeyError):
            continue
    return tuple(resources)


def _bash_receipt_refs(receipt: BashExecutionReceipt) -> tuple[ResourceRef, ...]:
    return tuple(ref for ref in (
        receipt.program_ref, receipt.input_manifest_ref, receipt.stdout_ref, receipt.stderr_ref,
    ) if ref is not None)


def bash_audit_artifact_refs(sources: Iterable[InteractionTrace]) -> set[ResourceRef]:
    """Identify Bash bookkeeping even when the same file has an ArtifactSourceInput."""
    refs: set[ResourceRef] = set()
    for trace in sources:
        for accepted in trace.accepted_tool_requests:
            if isinstance(accepted, AcceptedBashToolRequest):
                if accepted.command is not None:
                    refs.add(accepted.command.program.resource_ref)
                if accepted.receipt is not None:
                    refs.update(_bash_receipt_refs(accepted.receipt))
    return refs


def tool_result_artifact_refs(trace: InteractionTrace) -> dict[str, tuple[ResourceRef, ...]]:
    """Files published by each tool's committed receipt."""
    refs = {}
    for accepted in trace.accepted_tool_requests:
        if accepted.tool_name == "write_artifact" and accepted.receipt is not None:
            refs[accepted.action_id] = (accepted.receipt.resource_ref,)
        elif accepted.tool_name == "bash" and accepted.receipt is not None:
            refs[accepted.action_id] = _bash_receipt_refs(accepted.receipt)
    for record in trace.experiment_records:
        receipt = record.receipt
        if receipt is not None:
            frozen_refs = (receipt.frozen_ref,) if receipt.frozen_ref is not None else ()
            refs[record.action_id] = (*receipt.result_refs, *receipt.diagnostic_refs, *frozen_refs)
    return refs


def trace_resource_refs(trace: InteractionTrace) -> tuple[ResourceRef, ...]:
    refs = list(input_resource_refs(trace.inputs))
    refs.extend(trace.input_artifact_refs)
    if trace.history_compaction is not None:
        refs.extend((*trace.history_compaction.prior_snapshot_refs, trace.history_compaction.snapshot_ref))
    published = tool_result_artifact_refs(trace)
    for accepted in trace.accepted_tool_requests:
        if accepted.tool_name == "bash" and accepted.command is not None:
            refs.append(accepted.command.program.resource_ref)
        if accepted.tool_name != "retrieval_experiment":
            refs.extend(published.get(accepted.action_id, ()))
    for record in trace.experiment_records:
        refs.extend(published.get(record.action_id, ()))
    return tuple(dict.fromkeys(refs))
