"""Request-local materialization of committed Conversation execution inputs."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from personal_agent.application.artifacts.models import artifact_file_path
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.tool_result import ToolResultView
from personal_agent.application.conversation.models import (
    OFFLOADED_OUTPUT_REFETCH,
    ActionObservation,
    DecisionFeedback,
    InteractionInput,
)
from personal_agent.application.conversation.observation_bounds import fit_observation_preview, tool_payload_max_bytes
from personal_agent.capabilities.contracts.model import ModelActionDefinition

SERVICE_ARTIFACT_REPAIR_UNAVAILABLE_TEXT = 'No declared read or search action accepts original `{file_path}` in this request.'

SERVICE_ARTIFACT_REPAIR_READ_TEXT = 'Use `{tool}` with `file_path` set to `{file_path}` and choose a relevant `start_line`.'

SERVICE_ARTIFACT_REPAIR_SEARCH_TEXT = 'Use `{tool}` with `file_path` set to `{file_path}` and a `keyword` to locate relevant content.'

SERVICE_ARTIFACT_REFETCH_TEXT = 'Duplicate tool call. Execution skipped.'


READ_FILE_CAPABILITY = "read_file"
GREP_FILE_CAPABILITY = "grep_file"
FILE_READ_CAPABILITIES = frozenset({READ_FILE_CAPABILITY, GREP_FILE_CAPABILITY})


def file_read_actions(actions: Sequence[ModelActionDefinition]) -> tuple[ModelActionDefinition, ...]:
    return tuple(action for action in actions
                 if action.kind == "tool" and action.target_name in FILE_READ_CAPABILITIES)


def _file_reading_guidance(
    file_path: str,
    actions: Sequence[ModelActionDefinition],
) -> str:
    guidance = []
    for action in file_read_actions(actions):
        template = (SERVICE_ARTIFACT_REPAIR_READ_TEXT if action.target_name == READ_FILE_CAPABILITY
                    else SERVICE_ARTIFACT_REPAIR_SEARCH_TEXT)
        guidance.append(template.format(tool=action.name, file_path=file_path))
    return " ".join(guidance) or SERVICE_ARTIFACT_REPAIR_UNAVAILABLE_TEXT.format(file_path=file_path)


def _materialize_artifact_repair(
    feedback: DecisionFeedback,
    actions: Sequence[ModelActionDefinition],
) -> DecisionFeedback:
    ref = feedback.artifact_recovery_ref
    if ref is None:
        return feedback
    repair = _file_reading_guidance(artifact_file_path(ref), actions)
    return feedback.model_copy(update={"required_repair": repair, "artifact_recovery_ref": None})


def _observation_preview(payload: dict) -> str | None:
    excerpt = payload.get("observation_excerpt")
    return excerpt if isinstance(excerpt, str) and excerpt else None


def _with_offloaded_preview(
    compact_payload: dict,
    preview: str | None,
    actions: Sequence[ModelActionDefinition],
    *,
    previously_omitted: int | None,
    result_view: ToolResultView | None,
) -> dict:
    retrieval = compact_payload["retrieval"]
    path = artifact_file_path(ResourceRef.model_validate(retrieval["resource_ref"]))
    guide = _file_reading_guidance(path, actions)
    projected = {**compact_payload, "retrieval": {**retrieval, "read_more": guide}}
    return fit_observation_preview(projected, preview or "", previously_omitted=previously_omitted,
                                   max_bytes=tool_payload_max_bytes(result_view))


def materialize_interaction_inputs(
    inputs: Iterable[InteractionInput],
    *,
    actions: Sequence[ModelActionDefinition] | None = None,
) -> tuple[InteractionInput, ...]:
    """Project committed observations for the current model consumer.

    The main request supplies action declarations so an offloaded result can
    carry a bounded preview and a usable route to the complete artifact.
    Evidence-only projections retain the resource reference and omission facts.
    Read windows are already bounded evidence and remain visible verbatim.

    """

    materialized: list[InteractionInput] = []
    for item in inputs:
        if isinstance(item, DecisionFeedback) and item.reason_code == OFFLOADED_OUTPUT_REFETCH:
            materialized.append(item.model_copy(update={
                "message": SERVICE_ARTIFACT_REFETCH_TEXT,
                "repairable_fields": (),
                "required_repair": "",
                "artifact_recovery_ref": None,
            }))
            continue
        if isinstance(item, DecisionFeedback) and item.artifact_recovery_ref is not None:
            materialized.append(
                _materialize_artifact_repair(item, actions) if actions is not None
                else item.model_copy(update={"artifact_recovery_ref": None})
            )
            continue
        if not isinstance(item, ActionObservation):
            materialized.append(item)
            continue
        retrieval = item.payload.get("retrieval")
        if (
            item.capability_id in FILE_READ_CAPABILITIES
            or not isinstance(retrieval, dict)
            or not isinstance(retrieval.get("resource_ref"), dict)
        ):
            materialized.append(item)
            continue
        compact_payload = {
            key: value
            for key, value in item.payload.items()
            if key in {"ok", "error", "error_kind", "status", "data"}
        }
        compact_payload.update({
            "observation_excerpt_removed": True,
            "retrieval": retrieval,
        })
        if actions is not None:
            omitted = item.payload.get("observation_excerpt_omitted_chars")
            compact_payload = _with_offloaded_preview(
                compact_payload, _observation_preview(item.payload),
                actions if item.status == "succeeded" else (),
                previously_omitted=omitted if isinstance(omitted, int) and omitted >= 0 else None,
                result_view=item.result_view,
            )
        materialized.append(item.model_copy(update={"payload": compact_payload}))
    return tuple(materialized)


def select_visible_successful_observations(
    inputs: Iterable[InteractionInput],
    *,
    excluded_capability_ids: frozenset[str] = frozenset(),
) -> tuple[ActionObservation, ...]:
    """Select successful execution facts from the canonical visible projection.

    Callers may use non-emptiness to decide whether grounded execution facts
    exist. Relevance, sufficiency, goal satisfaction, and completion remain
    semantic decisions outside this selector.
    """

    return tuple(
        item
        for item in materialize_interaction_inputs(inputs)
        if isinstance(item, ActionObservation)
        and item.status == "succeeded"
        and item.evidence_eligible
        and item.capability_id not in excluded_capability_ids
    )


__all__ = [
    "materialize_interaction_inputs",
    "select_visible_successful_observations",
]
