"""Derive visible resources and Bash input paths from the current task branch."""

from personal_agent.application.artifacts.models import artifact_file_path
from personal_agent.application.bash_execution.models import BashInputScope, BashWorkspaceFile, validate_workspace_path
from personal_agent.kernel.contracts.resource import ResourceRef

from .analysis_tasks import TaskHistorySource, task_traces
from .artifact_sources import bash_audit_artifact_refs, trace_resource_refs
from .model_history import selected_analysis_turns, task_switch_input_indices
from .models import ActionObservation, InteractionTrace
from .skills import LOAD_SKILL_CAPABILITY


def readable_resource_refs(trace: InteractionTrace, history: TaskHistorySource) -> tuple[ResourceRef, ...]:
    sources = _resource_source_traces(trace, history)
    return _readable_branch_refs(sources)

def _readable_branch_refs(sources: tuple[InteractionTrace, ...]) -> tuple[ResourceRef, ...]:
    current_ref = sources[-1].turn_id
    return tuple(dict.fromkeys(ref for item in sources
                               for ref in trace_resource_refs(
                                   item, include_goal_drafts=item.turn_id == current_ref)))

def bash_workspace_files(
    trace: InteractionTrace, history: TaskHistorySource, *, input_scope: BashInputScope = "history",
) -> tuple[BashWorkspaceFile, ...]:
    sources = _resource_source_traces(trace, history)
    attachment_refs = dict.fromkeys(ref for source in sources for ref in source.input_artifact_refs)
    refs = tuple(attachment_refs) if input_scope == "attachments" else _readable_branch_refs(sources)
    audit_only = bash_audit_artifact_refs(sources).difference(attachment_refs) if input_scope == "task" else set()
    names = {item.resource.resource_ref: item.resource.filename for source in sources
             for item in source.inputs if item.kind == "artifact_source"
             and item.resource.resource_ref in attachment_refs}
    paths = {}
    counts = {}
    for ref in refs:
        if ref in audit_only:
            continue
        path = artifact_file_path(ref)
        if ref in names:
            try:
                path = validate_workspace_path(f"attachments/{names[ref]}")
            except ValueError:
                pass
        paths[ref] = path
        key = path.casefold()
        counts[key] = counts.get(key, 0) + 1
    ordinary = tuple(BashWorkspaceFile(
        name=path if counts[path.casefold()] == 1 else f"versions/{ref.resource_id}/{ref.revision}/{path.rsplit('/', 1)[-1]}",
        resource_ref=ref,
    ) for ref, path in paths.items())
    return (*ordinary, *_skill_workspace_files(sources))

def loaded_skill_workspace_files(trace: InteractionTrace, history: TaskHistorySource) -> tuple[BashWorkspaceFile, ...]:
    return _skill_workspace_files(_resource_source_traces(trace, history))

def _resource_source_traces(trace: InteractionTrace, history: TaskHistorySource) -> tuple[InteractionTrace, ...]:
    return (*selected_analysis_turns(trace, task_traces(trace, history)), trace)

def _skill_workspace_files(sources: tuple[InteractionTrace, ...]) -> tuple[BashWorkspaceFile, ...]:
    files: dict[str, BashWorkspaceFile] = {}
    for source in sources:
        loads = [
            (index, item.skill_scripts) for index, item in enumerate(source.inputs)
            if isinstance(item, ActionObservation) and item.capability_id == LOAD_SKILL_CAPABILITY
            and item.status == "succeeded" and item.skill_scripts is not None
        ]
        if not loads:
            continue
        excluded = task_switch_input_indices(source)
        for index, scripts in loads:
            if index not in excluded:
                files.update((file.name, file) for file in scripts.files)
    return tuple(files.values())
