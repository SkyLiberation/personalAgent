"""Resource admission and evidence for Artifact file reads."""

from collections.abc import Iterable
from functools import partial
from typing import Any

from personal_agent.application.artifacts.models import resolve_artifact_file
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.prompt_registry import PromptCatalog

from .analysis_tasks import task_traces
from .context_materialization import FILE_READ_CAPABILITIES, GREP_FILE_CAPABILITY, READ_FILE_CAPABILITY
from .model_history import recorded_history_artifact_refs
from .models import ActionObservation, DecisionFeedback, InteractionInput
from .ports import ConversationRevisionStore, InteractionToolPort
from .resource_projection import readable_resource_refs
from .tool_step import HistoryResourceCheck, ToolStepCall, ToolStepHandler
from .todo_tools import readable_todo_artifact_refs


ARTIFACT_READ_HANDLER = "artifact_read.v1"


def offloaded_resources(inputs: Iterable[InteractionInput]) -> dict[str, tuple[str, str | None, dict[str, Any]]]:
    """Use producing observations to recognize requests whose original is already saved."""
    offloaded = {}
    for item in inputs:
        if (not isinstance(item, ActionObservation) or item.status != "succeeded"
                or item.capability_id in FILE_READ_CAPABILITIES):
            continue
        retrieval = item.payload.get("retrieval")
        ref = retrieval.get("resource_ref") if isinstance(retrieval, dict) else None
        if isinstance(ref, dict) and ref.get("resource_id"):
            offloaded[str(ref["resource_id"])] = (item.capability_id, item.execution_request_digest, ref)
    return offloaded


class ArtifactReadContribution:
    def __init__(self, tools: InteractionToolPort, journal: ConversationRevisionStore, *,
                 prompts: PromptCatalog) -> None:
        self._tools = tools
        self._journal = journal
        self._prompts = prompts

    def read_handler(self, validate_history: HistoryResourceCheck | None) -> ToolStepHandler:
        return ToolStepHandler(ARTIFACT_READ_HANDLER, tool_names=frozenset({READ_FILE_CAPABILITY}),
                               admit=partial(self.admit, validate_history), execute=self.execute)

    def search_handler(self, validate_history: HistoryResourceCheck | None) -> ToolStepHandler:
        return ToolStepHandler("artifact_search.v1", tool_names=frozenset({GREP_FILE_CAPABILITY}),
                               admit=partial(self.admit, validate_history), execute=self.execute)

    def admit(self, validate_history: HistoryResourceCheck | None, call: ToolStepCall) -> DecisionFeedback | None:
        trace = self._journal.get(call.scope.turn_id)
        try:
            resource_ref = resolve_artifact_file(
                call.action.arguments["file_path"], readable_resource_refs(trace, self._journal),
                principal=trace.principal, prompts=self._prompts,
            )
        except PermissionError:
            return DecisionFeedback(
                action_id=call.action.action_id, reason_code="artifact_reference_invalid",
                message=self._prompts.render("conversation.service.resource_reference_not_allowed"),
                repairable_fields=("arguments",), immutable_fields=("action_id", "tool_name"),
                required_repair=self._prompts.render("conversation.service.resource_reference_repair"),
            )
        if validate_history is not None:
            validate_history(trace, resource_ref)
        return None

    def execute(self, call: ToolStepCall) -> ActionObservation:
        action = call.action
        trace = self._journal.get(call.scope.turn_id)
        result = self._tools.invoke_interaction(
            action.tool_name, action.arguments, execution_scope=call.scope, tool_call_id=action.action_id,
            origin=call.origin, source_platform=call.source_platform,
            allowed_resource_refs=readable_resource_refs(trace, self._journal),
            expected_binding=action.binding,
        )
        success = result["ok"] is True
        payload = result["data"] if success else result
        eligible = False
        if success:
            ref = ResourceRef.model_validate(payload["resource_ref"])
            eligible = (ref not in recorded_history_artifact_refs(task_traces(trace, self._journal))
                        and ref not in readable_todo_artifact_refs(trace, self._journal))
            payload = {"ok": True, **payload}
        return ActionObservation(kind="tool_result", action_id=action.action_id, capability_id=action.tool_name,
                                 status="succeeded" if success else "failed", payload=payload, evidence_eligible=eligible)
