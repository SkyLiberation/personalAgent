"""Project visible interaction inputs without changing the underlying execution receipts."""

from collections.abc import Iterable, Mapping
import json

from pydantic import BaseModel, ConfigDict

from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS
from .context_materialization import (
    FILE_READ_CAPABILITIES,
    GREP_FILE_CAPABILITY,
)
from .models import ActionObservation, ArtifactSourceInput, DecisionFeedback, InteractionInput, InteractionTrace
from .history_models import HistoryNode
from personal_agent.application.artifacts.models import artifact_file_path
from personal_agent.capabilities.contracts.model import ModelActionDefinition
from .file_search import GrepFileArguments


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
    actions: tuple[ModelActionDefinition, ...], prompts: PromptCatalog,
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
                                                        prompts=prompts, attachment_actions=actions))
                remaining.remove(ref)
        if attached:
            sections[len(turn.messages) - 1] = "\n\n".join(attached)
    return sections


_DIAGNOSTIC_LABELS = frozenset({"schema_enum", "schema_type", "schema_required", "schema_additionalProperties"})


def render_decision_feedback(
    feedback: DecisionFeedback, *, prompts: PromptCatalog, submitted_arguments: Mapping[str, object] | None = None,
) -> str:
    message = (prompts.render("conversation.context.feedback.action", action_name=feedback.action_name, message=feedback.message)
               if feedback.action_name else feedback.message)
    details = []
    for diagnostic in feedback.action_diagnostics:
        error_type = diagnostic.error_type
        key = diagnostic.field_path.removeprefix("$.")
        if error_type == "schema_enum" and submitted_arguments is not None and key in submitted_arguments:
            value = json.dumps(submitted_arguments[key], ensure_ascii=False)
            if len(value) <= 512:
                details.append(prompts.render("conversation.context.feedback.schema_enum_value",
                    path=diagnostic.field_path, value=value))
                continue
        problem = (prompts.get(f"conversation.context.feedback.{error_type}").template
                   if error_type in _DIAGNOSTIC_LABELS
                   else prompts.render("conversation.context.feedback.other", error_type=error_type))
        details.append(prompts.render("conversation.context.feedback.field", path=diagnostic.field_path, problem=problem))
    calls = [prompts.render("conversation.context.feedback.unpaired", action_name=call.name, call_id=call.call_id,
                            arguments=json.dumps(call.arguments, ensure_ascii=False))
             for call in feedback.rejected_action_invocations]
    repair = feedback.required_repair.strip()
    if (len(details) == len(feedback.action_diagnostics) == 1
            and feedback.action_diagnostics[0].error_type == "schema_enum"
            and repair == prompts.get("conversation.action_protocol_repair").template.strip()):
        repair = ""
    return "\n".join(part for part in (message, *details, *calls, repair) if part)


def _render_observation(
    observation: ActionObservation, item: ProjectedInteractionInput, *, prompts: PromptCatalog, native_tool_result: bool,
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
        parts = [prompts.render("conversation.context.tool.outcome_unknown", tool_name=observation.capability_id)]
    else:
        status = prompts.get(f"conversation.context.state.{observation.status}").template
        parts = [prompts.render("conversation.context.tool.status", tool_name=observation.capability_id, status=status)]
    if native_tool_result and view is not None and view.leading_text:
        parts.insert(0, view.leading_text)
    if not native_tool_result:
        parts.append(prompts.render("conversation.context.tool.call", action_id=observation.action_id))
    if observation.todo_item is not None:
        parts.append(prompts.render("conversation.context.tool.todo_item", item_id=observation.todo_item.item_id))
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
        parts.append(prompts.render("conversation.context.tool.error", error=error or error_kind))
    preview = payload.pop("observation_excerpt", None)
    omitted = payload.pop("observation_excerpt_omitted_chars", None)
    payload.pop("observation_excerpt_removed", None)
    retrieval = payload.pop("retrieval", None)
    if isinstance(retrieval, dict):
        ref = retrieval.get("resource_ref")
        if isinstance(ref, dict) and ref.get("resource_id"):
            parts.append(prompts.render("conversation.context.tool.resource",
                file_path=artifact_file_path(ResourceRef.model_validate(ref))))
        if retrieval.get("total_lines") is not None:
            parts.append(prompts.render("conversation.context.tool.lines", lines=retrieval["total_lines"]))
        if omitted is not None:
            parts.append(prompts.render("conversation.context.tool.omitted", count=omitted))
        elif retrieval.get("omitted_chars"):
            parts.append(prompts.render("conversation.context.tool.legacy_omitted", count=retrieval["omitted_chars"]))
        if retrieval.get("unavailable_reason"):
            parts.append(retrieval["unavailable_reason"])
        if retrieval.get("read_more"):
            parts.append(retrieval["read_more"])
    elif omitted is not None:
        parts.append(prompts.render("conversation.context.tool.omitted", count=omitted))
    if observation.capability_id in FILE_READ_CAPABILITIES:
        # Authorization and version checks use the original typed receipt.
        payload.pop("content_digest", None)
        ref = payload.pop("resource_ref", None)
        if isinstance(ref, dict) and ref.get("resource_id"):
            parts.append(prompts.render("conversation.context.tool.source",
                file_path=artifact_file_path(ResourceRef.model_validate(ref))))
        total_lines = payload.pop("total_lines", None)
        if total_lines is not None:
            parts.append(prompts.render("conversation.context.tool.lines", lines=total_lines))
        explanation = payload.pop("explanation", "")
        if explanation:
            parts.append(explanation)
    if observation.capability_id == "write_artifact" and isinstance(data, dict):
        if ref := data.get("resource_ref"):
            parts.append(prompts.render("conversation.context.tool.resource",
                file_path=artifact_file_path(ResourceRef.model_validate(ref))))
    if payload:
        parts.append(prompts.render("conversation.context.tool.data", data=json.dumps(payload, ensure_ascii=False)))
    if item.executed_query is not None:
        parts.append(prompts.render("conversation.context.tool.query",
            query=item.executed_query.model_dump_json(exclude_none=True)))
    elif view is not None and view.query is not None:
        parts.append(prompts.render("conversation.context.tool.query",
            query=json.dumps(view.query, ensure_ascii=False, separators=(",", ":"))))
    if plain_text:
        parts.append(data)
    if isinstance(preview, str) and preview:
        parts.append(prompts.render("conversation.tool_result.preview", preview=preview))
    return "\n\n".join(parts)


def render_interaction_input(
    item: ProjectedInteractionInput, *, prompts: PromptCatalog = DEFAULT_PROMPTS, native_tool_result: bool = False,
    attachment_actions: tuple[ModelActionDefinition, ...] | None = None,
) -> str:
    """Present decision facts and keep actual source lines and call data verbatim."""
    observation = item.observation
    if isinstance(observation, DecisionFeedback):
        return render_decision_feedback(observation, prompts=prompts)
    if isinstance(observation, ActionObservation):
        if fact := observation.injected_context:
            return prompts.render("conversation.context.execution_data", data=fact.model_dump_json(exclude_none=True))
        if notice := observation.deferred_notice:
            return prompts.render("conversation.deferred_result", data=json.dumps({
                "work": notice.work.model_dump(mode="json"), "version": notice.version,
                "status": notice.status, "summary": notice.summary,
                "resources": [{"ref": ref.model_dump(mode="json"), "file_path": artifact_file_path(ref)}
                              for ref in notice.resources],
            }, ensure_ascii=False))
        return _render_observation(observation, item, prompts=prompts, native_tool_result=native_tool_result)
    if isinstance(observation, ArtifactSourceInput):
        from .file_tools import attachment_address

        resource = observation.resource
        if address := attachment_address(resource, attachment_actions):
            return prompts.render(
                "conversation.context.attachment.text", filename=resource.filename,
                size=resource.size_bytes, file_path=address,
            )
        return prompts.render(
            "conversation.context.attachment.metadata", filename=resource.filename,
            size=resource.size_bytes,
        )
    return prompts.render("conversation.context.execution_data", data=item.model_dump_json(exclude_none=True))
