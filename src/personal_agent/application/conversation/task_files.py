"""Read-only task files derived from the live local delegation tree."""

from collections.abc import Iterator
from itertools import chain
from dataclasses import dataclass

from personal_agent.application.artifacts.models import artifact_file_path
from personal_agent.kernel.contracts.resource import ResourceRef

from .analysis_tasks import TaskHistorySource, delegated_trace, task_traces
from .artifact_sources import input_resource_refs, trace_resource_refs
from .deferred_results import parent_task
from .model_history import prior_analysis_turns
from .models import DelegatedTurnSource, InteractionTrace
from .session_inbox import submitted_turn_id
from .todo_tools import readable_todo_artifact_refs


@dataclass(frozen=True, slots=True)
class TaskFile:
    ref: ResourceRef
    attachment_name: str | None = None

    @property
    def path(self) -> str:
        return artifact_file_path(self.ref)


def task_root(trace: InteractionTrace, journal: TaskHistorySource) -> InteractionTrace:
    """Ascend only live, registered edges. A session name or supplied path proves nothing."""
    seen: set[str] = set()
    while isinstance(source := trace.input_source, DelegatedTurnSource):
        parent = journal.get(source.parent.turn_id)
        if (trace.turn_id in seen or parent is None or parent_task(parent) != source.parent
                or parent.principal != trace.principal or trace.session_id != source.child_session_id
                or trace.turn_id != submitted_turn_id(trace.principal, trace.session_id, source.activation_id)
                or source not in journal.child_activations(source.parent, active_only=True)):
            raise PermissionError("文件访问缺少有效的本地委派绑定")
        seen.add(trace.turn_id)
        trace = parent
    return trace


def _members(root: InteractionTrace, journal: TaskHistorySource) -> Iterator[InteractionTrace]:
    """Include published files from settled activations even after their leases end."""
    pending = [root]
    seen = {root.turn_id}
    while pending:
        member = pending.pop()
        yield member
        parent = parent_task(member)
        for activation in journal.child_activations(parent):
            if activation.parent != parent:
                raise PermissionError("子任务登记与文件所属任务不符")
            child = delegated_trace(activation, journal.get)
            if child is None:
                continue
            if child.turn_id in seen:
                raise PermissionError("文件所属任务存在重复激活")
            seen.add(child.turn_id)
            pending.append(child)


def branch_traces(trace: InteractionTrace, journal: TaskHistorySource) -> tuple[InteractionTrace, ...]:
    return (*prior_analysis_turns(trace, task_traces(trace, journal)), trace)


def branch_resource_refs(trace: InteractionTrace, history: TaskHistorySource) -> tuple[ResourceRef, ...]:
    """Private branch records for existing tool, history and edit grants."""
    return _branch_refs(trace, history, branch_traces(trace, history))


def _branch_refs(
    trace: InteractionTrace, history: TaskHistorySource, sources: tuple[InteractionTrace, ...],
) -> tuple[ResourceRef, ...]:
    refs = dict.fromkeys(ref for item in sources for ref in trace_resource_refs(item))
    return (*refs, *readable_todo_artifact_refs(trace, history))


def task_files(trace: InteractionTrace, journal: TaskHistorySource) -> tuple[TaskFile, ...]:
    """One file namespace for read, grep and the read-only Bash input mount."""
    root = task_root(trace, journal)
    previous = prior_analysis_turns(root, task_traces(root, journal))
    files: dict[ResourceRef, TaskFile] = {}
    for turn in chain(previous, _members(root, journal)):
        if turn.principal != trace.principal:
            raise PermissionError("文件不属于当前主体")
        names = {item.resource.resource_ref: item.resource.filename for item in turn.inputs
                 if item.kind == "artifact_source" and item.resource.resource_ref in turn.input_artifact_refs}
        published = (ref for request in turn.accepted_tool_requests for ref in request.shared_files)
        for ref in (*turn.input_artifact_refs, *input_resource_refs(turn.inputs, include_sources=False), *published):
            if ref.owner == trace.principal and ref.resource_type == "artifact" and (ref not in files or ref in names):
                files[ref] = TaskFile(ref, names.get(ref))
    # History and execution records stay in their original branch, even when the
    # task shares a workspace. Never pass this union to generic or editing tools.
    branch = (*previous, trace) if root.turn_id == trace.turn_id else branch_traces(trace, journal)
    for ref in _branch_refs(trace, journal, branch):
        if ref.owner == trace.principal and ref.resource_type == "artifact" and ref not in files:
            files[ref] = TaskFile(ref)
    return tuple(files.values())
