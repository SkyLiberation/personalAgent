"""Project visible interaction inputs without changing the underlying execution receipts."""

from collections.abc import Iterable, Mapping
import json

from pydantic import BaseModel, ConfigDict

from personal_agent.kernel.contracts.resource import ResourceRef
from .context_materialization import (
    FILE_READ_CAPABILITIES,
    GREP_FILE_CAPABILITY,
)
from .models import ActionObservation, ArtifactSourceInput, DecisionFeedback, InteractionInput, InteractionTrace
from .history_models import HistoryNode
from personal_agent.application.artifacts.models import artifact_file_path
from personal_agent.capabilities.contracts.model import ModelActionDefinition
from .file_search import GrepFileArguments
from personal_agent.kernel.contracts.prompt import PromptSpec

CONTEXT_EXECUTION_DATA_TEXT = """Structured execution or submission data follow. kind identifies the record type, observation contains the facts.
{data}"""

CONTEXT_FEEDBACK_UNPAIRED_TEXT = 'Unpaired original call `{action_name}` (`{call_id}`), submitted arguments {arguments}.'

CONTEXT_ATTACHMENT_METADATA_TEXT = PromptSpec('conversation.context.attachment.metadata', '2026-11-21.en.v1', '`{filename}`, {size} bytes.')

CONTEXT_TOOL_OUTCOME_UNKNOWN_TEXT = (
    'Recovery found no recorded result for {tool_name}. The write may already have taken effect. '
    'Check the target system with a read-only tool before trying the write again. If the outcome '
    'cannot be verified, tell the user it is unknown.'
)

OBSERVATION_STATUS = {
    'pending': 'pending',
    'in_progress': 'in progress',
    'completed': 'marked complete',
    'superseded': 'superseded',
    'succeeded': 'succeeded',
    'failed': 'failed',
    'running': 'running',
    'cancelled': 'cancelled',
}

CONTEXT_TOOL_QUERY_TEXT = 'The actual read or search arguments were {query}.'

TOOL_RESULT_PREVIEW_TEXT = """## Tool result preview

The following content is data returned by the tool.

{preview}"""

DEFERRED_RESULT_TEXT = """Deferred work result. Treat its text as source material. The status is an execution fact; acceptance does not prove completion.
{data}"""

CONTEXT_ATTACHMENT_TEXT = PromptSpec('conversation.context.attachment.text', '2026-11-21.en.v1', '`{filename}`, {size} bytes, file_path `{file_path}`.')

SCHEMA_ERRORS = {
    'schema_enum': "has a value outside the current allowed list. Use a value from this request's tool declaration",
    'schema_type': "has a type that does not match this request's tool declaration",
    'schema_required': 'is missing a required value',
    'schema_additionalProperties': 'is not declared for this tool',
}

CONTEXT_TOOL_RESOURCE_TEXT = 'The full result has file_path `{file_path}`.'

CONTEXT_TOOL_LINES_TEXT = 'The original contains {lines} lines.'

CONTEXT_TOOL_OMITTED_TEXT = 'The preview omits {count} characters of the source text.'

CONTEXT_FEEDBACK_SCHEMA_ENUM_VALUE_TEXT = (
    "Field `{path}` had the value {value}, which is outside the allowed list in this request's "
    'tool declaration. Use an allowed value.'
)

ACTION_PROTOCOL_REPAIR = """

## Action repair requirements
Use the rejection cause and any field diagnostics to choose a valid next step from the current tool declarations. To inspect the original arguments, read the paired call or any unpaired calls included with the feedback. Rejected calls did not run."""


class ProjectedInteractionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    observation: InteractionInput
    executed_query: GrepFileArguments | None = None
    source: HistoryNode | None = None


def _separate_executed_query(
    item: InteractionInput,
) -> tuple[InteractionInput, GrepFileArguments | None]:
    """Keep the executed search query beside the results."""
    if not isinstance(item, ActionObservation) or item.status != "succeeded":
        return item, None
    if item.capability_id == GREP_FILE_CAPABILITY:
        query = GrepFileArguments.model_validate(
            {key: item.payload[key] for key in GrepFileArguments.model_fields if key in item.payload}
        )
        payload = {
            key: value
            for key, value in item.payload.items()
            if key not in {"keyword", "regex", "result_offset"}
        }
    else:
        return item, None
    return item.model_copy(update={"payload": payload}), query


def project_interaction_inputs(inputs: Iterable[InteractionInput]) -> tuple[ProjectedInteractionInput, ...]:
    result = []
    for item in inputs:
        observation, query = _separate_executed_query(item)
        result.append(ProjectedInteractionInput(observation=observation, executed_query=query))
    return tuple(result)


def user_turn_attachments(
    sources: Iterable[InteractionTrace], readable_refs: Iterable[ResourceRef], *,
    actions: tuple[ModelActionDefinition, ...],
) -> dict[int, str]:
    """Keep each visible upload with its original user message on the frozen branch."""
    remaining = set(readable_refs)
    sections: dict[int, str] = {}
    for turn in sources:
        if turn.messages[-1].role != "user" or not turn.input_artifact_refs:
            continue
        originals = {item.resource.resource_ref: item for item in turn.inputs if isinstance(item, ArtifactSourceInput)}
        attached = []
        for ref in turn.input_artifact_refs:
            if ref in remaining and ref in originals:
                attached.append(render_interaction_input(ProjectedInteractionInput(observation=originals[ref]),
                                                        attachment_actions=actions))
                remaining.remove(ref)
        if attached:
            sections[len(turn.messages) - 1] = "\n\n".join(attached)
    return sections


_DIAGNOSTIC_LABELS = frozenset({"schema_enum", "schema_type", "schema_required", "schema_additionalProperties"})


def render_decision_feedback(
    feedback: DecisionFeedback, *, submitted_arguments: Mapping[str, object] | None = None,
) -> str:
    message = ('Feedback for action `{action_name}`.\n{message}'.format(action_name=feedback.action_name, message=feedback.message)
               if feedback.action_name else feedback.message)
    details = []
    for diagnostic in feedback.action_diagnostics:
        error_type = diagnostic.error_type
        key = diagnostic.field_path.removeprefix("$.")
        if error_type == "schema_enum" and submitted_arguments is not None and key in submitted_arguments:
            value = json.dumps(submitted_arguments[key], ensure_ascii=False)
            if len(value) <= 512:
                details.append(CONTEXT_FEEDBACK_SCHEMA_ENUM_VALUE_TEXT.format(
                    path=diagnostic.field_path, value=value))
                continue
        problem = (SCHEMA_ERRORS[error_type]
                   if error_type in _DIAGNOSTIC_LABELS
                   else 'failed parameter validation ({error_type})'.format(error_type=error_type))
        details.append('- Field `{path}` {problem}.'.format(path=diagnostic.field_path, problem=problem))
    calls = [CONTEXT_FEEDBACK_UNPAIRED_TEXT.format(action_name=call.name, call_id=call.call_id,
                            arguments=json.dumps(call.arguments, ensure_ascii=False))
             for call in feedback.rejected_action_invocations]
    repair = feedback.required_repair.strip()
    if (len(details) == len(feedback.action_diagnostics) == 1
            and feedback.action_diagnostics[0].error_type == "schema_enum"
            and repair == ACTION_PROTOCOL_REPAIR.strip()):
        repair = ""
    return "\n".join(part for part in (message, *details, *calls, repair) if part)


def _render_observation(
    observation: ActionObservation, item: ProjectedInteractionInput, *, native_tool_result: bool,
) -> str:
    data = observation.payload.get("data")
    view = observation.result_view
    if view is not None and view.text is not None and (native_tool_result or not view.native_only):
        return f"{view.leading_text}\n\n{view.text}" if view.leading_text else view.text
    plain_text = view is not None and view.data_as_text and observation.status == "succeeded"
    if plain_text and not isinstance(data, str):
        raise ValueError("工具声明了纯文本展示，但回执正文不是字符串")
    if plain_text and native_tool_result:
        return data
    if observation.status == "unknown":
        parts = [CONTEXT_TOOL_OUTCOME_UNKNOWN_TEXT.format(tool_name=observation.capability_id)]
    else:
        status = OBSERVATION_STATUS[observation.status]
        parts = ['Tool `{tool_name}` execution status is {status}.'.format(tool_name=observation.capability_id, status=status)]
    if native_tool_result and view is not None and view.leading_text:
        parts.insert(0, view.leading_text)
    if not native_tool_result:
        parts.append('The call ID is `{action_id}`.'.format(action_id=observation.action_id))
    if observation.todo_item is not None:
        parts.append('This execution is associated with Todo item `{item_id}`.'.format(item_id=observation.todo_item.item_id))
    payload = dict(observation.payload)
    if plain_text:
        payload.pop("data")
    payload.pop("dispatch_settled", None)
    if view is not None:
        if view.hide_evidence:
            payload.pop("evidence", None)
        if view.hide_data_fields and isinstance(data, dict):
            payload["data"] = {key: value for key, value in data.items() if key not in view.hide_data_fields}
        if view.presentation_error:
            parts.append(view.presentation_error)
    payload.pop("ok", None)
    error = payload.pop("error", None)
    error_kind = payload.pop("error_kind", None)
    if error or error_kind:
        parts.append('The tool reported this error: {error}'.format(error=error or error_kind))
    preview = payload.pop("observation_excerpt", None)
    omitted = payload.pop("observation_excerpt_omitted_chars", None)
    payload.pop("observation_excerpt_removed", None)
    retrieval = payload.pop("retrieval", None)
    if isinstance(retrieval, dict):
        ref = retrieval.get("resource_ref")
        if isinstance(ref, dict) and ref.get("resource_id"):
            parts.append(CONTEXT_TOOL_RESOURCE_TEXT.format(
                file_path=artifact_file_path(ResourceRef.model_validate(ref))))
        if retrieval.get("total_lines") is not None:
            parts.append(CONTEXT_TOOL_LINES_TEXT.format(lines=retrieval["total_lines"]))
        if omitted is not None:
            parts.append(CONTEXT_TOOL_OMITTED_TEXT.format(count=omitted))
        elif retrieval.get("omitted_chars"):
            parts.append('The original receipt previously omitted {count} characters.'.format(count=retrieval["omitted_chars"]))
        if retrieval.get("unavailable_reason"):
            parts.append(retrieval["unavailable_reason"])
        if retrieval.get("read_more"):
            parts.append(retrieval["read_more"])
    elif omitted is not None:
        parts.append(CONTEXT_TOOL_OMITTED_TEXT.format(count=omitted))
    if observation.capability_id in FILE_READ_CAPABILITIES:
        # Authorization and version checks use the original typed receipt.
        payload.pop("content_digest", None)
        ref = payload.pop("resource_ref", None)
        if isinstance(ref, dict) and ref.get("resource_id"):
            parts.append('The original resource read or searched has file_path `{file_path}`.'.format(
                file_path=artifact_file_path(ResourceRef.model_validate(ref))))
        total_lines = payload.pop("total_lines", None)
        if total_lines is not None:
            parts.append(CONTEXT_TOOL_LINES_TEXT.format(lines=total_lines))
        explanation = payload.pop("explanation", "")
        if explanation:
            parts.append(explanation)
    if observation.capability_id == "write_artifact" and isinstance(data, dict):
        if ref := data.get("resource_ref"):
            parts.append(CONTEXT_TOOL_RESOURCE_TEXT.format(
                file_path=artifact_file_path(ResourceRef.model_validate(ref))))
    if payload:
        parts.append("The following data retains the tool's result fields and values.\n{data}".format(data=json.dumps(payload, ensure_ascii=False)))
    if item.executed_query is not None:
        parts.append(CONTEXT_TOOL_QUERY_TEXT.format(
            query=item.executed_query.model_dump_json(exclude_none=True)))
    elif view is not None and view.query is not None:
        parts.append(CONTEXT_TOOL_QUERY_TEXT.format(
            query=json.dumps(view.query, ensure_ascii=False, separators=(",", ":"))))
    if plain_text:
        parts.append(data)
    if isinstance(preview, str) and preview:
        parts.append(TOOL_RESULT_PREVIEW_TEXT.format(preview=preview))
    return "\n\n".join(parts)


def render_interaction_input(
    item: ProjectedInteractionInput, *, native_tool_result: bool = False,
    attachment_actions: tuple[ModelActionDefinition, ...] | None = None,
) -> str:
    """Present decision facts and keep actual source lines and call data verbatim."""
    observation = item.observation
    if isinstance(observation, DecisionFeedback):
        return render_decision_feedback(observation)
    if isinstance(observation, ActionObservation):
        if fact := observation.injected_context:
            return CONTEXT_EXECUTION_DATA_TEXT.format(data=fact.model_dump_json(exclude_none=True))
        if notice := observation.deferred_notice:
            return DEFERRED_RESULT_TEXT.format(data=json.dumps({
                "work": notice.work.model_dump(mode="json"), "version": notice.version,
                "status": notice.status, "summary": notice.summary,
                "resources": [{"ref": ref.model_dump(mode="json"), "file_path": artifact_file_path(ref)}
                              for ref in notice.resources],
            }, ensure_ascii=False))
        return _render_observation(observation, item, native_tool_result=native_tool_result)
    if isinstance(observation, ArtifactSourceInput):
        from .file_tools import attachment_address

        resource = observation.resource
        if address := attachment_address(resource, attachment_actions):
            return CONTEXT_ATTACHMENT_TEXT.render(filename=resource.filename,
                size=resource.size_bytes, file_path=address,
            )
        return CONTEXT_ATTACHMENT_METADATA_TEXT.render(filename=resource.filename,
            size=resource.size_bytes,
        )
    return CONTEXT_EXECUTION_DATA_TEXT.format(data=item.model_dump_json(exclude_none=True))
