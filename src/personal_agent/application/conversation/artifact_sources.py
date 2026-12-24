"""Current readable references projected only from named committed facts."""

from collections.abc import Callable, Iterable
from personal_agent.application.artifacts.models import ArtifactResourceItem
from personal_agent.kernel.contracts.background import CompletionNotice
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from .models import ActionObservation, ArtifactSourceInput, InteractionInput, InteractionTrace
from .source_reading import OffloadedSource


def input_resource_refs(inputs: Iterable[InteractionInput], *, include_sources: bool = True) -> tuple[ResourceRef, ...]:
    """Source records also index private files. Share only explicit inputs and result publications."""
    refs: list[ResourceRef] = []
    for item in inputs:
        if isinstance(item, ArtifactSourceInput) and include_sources:
            refs.append(item.resource.resource_ref)
        elif isinstance(item, ActionObservation) and item.deferred_notice is not None:
            refs.extend(item.deferred_notice.resources)
        elif isinstance(item, ActionObservation) and item.consumed_notice is not None:
            refs.extend(item.consumed_notice.resources)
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


def tool_result_artifact_refs(trace: InteractionTrace) -> dict[str, tuple[ResourceRef, ...]]:
    """Files published by each tool's committed receipt."""
    return {item.action_id: refs for item in trace.accepted_tool_requests if (refs := item.published) is not None}


def trace_resource_refs(trace: InteractionTrace) -> tuple[ResourceRef, ...]:
    refs = list(input_resource_refs(trace.inputs))
    refs.extend(trace.input_artifact_refs)
    if trace.history_compaction is not None:
        refs.extend((*trace.history_compaction.prior_snapshot_refs, trace.history_compaction.snapshot_ref))
    for item in trace.accepted_tool_requests:
        refs.extend(item.resources)
    return tuple(dict.fromkeys(refs))
