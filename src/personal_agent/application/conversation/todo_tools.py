"""Todo's control tool, scoped task projection, and model reading view."""

from hashlib import sha256
import json
from typing import cast

from personal_agent.application.artifacts.models import artifact_file_path
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import ExecutionScope, TurnId

from .analysis_tasks import TaskHistorySource
from personal_agent.plugins.core.tools.control_tools import ControlTool, ControlToolCall, ControlToolContext, ControlToolResult, control_definition
from .history_models import HistoryNode
from .models import DecisionFeedback, InteractionTrace, ModelCallDisposition
from .ports import InteractionArtifactPort
from .task_identity import task_binding
from .todo import TodoItemRef, TodoSnapshot, TodoWriteArguments, TodoWriteRefused, replace_todos
from personal_agent.kernel.contracts.prompt import PromptSpec

TODO_RECOVERY_TEXT = PromptSpec('conversation.todo.recovery', 'v1-en.1', """## Todo for this task

These are all last-reported items with their exact references and states. On the next `todo_write`, include every item that should remain and reuse its ref from this list or the tool receipt.

{checklist}""")

TODO_SNAPSHOT_PATH_TEXT = (
    'Read `{path}` with the available file-reading tool to recover the full wording of this '
    'checklist version. All member references and states are listed above.'
)

TODO_DESCRIPTION = (
    'Maintain the execution checklist for this task. Submit the complete replacement list. '
    'Omitting an old item removes it, and an empty list clears it. Keep an old item by '
    'submitting its exact ref and new status. Supply content for genuinely new items. Use at '
    'most twelve items and one in_progress item. Use pending, in_progress, or completed. New '
    'evidence may reopen completed items. Handle simple tasks directly.'
)

TODO_ERRORS = {
    'stale_version': (
        'The checklist baseline or item reference has expired. Use the exact references from this '
        "step's current checklist or the latest receipt."
    ),
    'unknown_item': (
        'The item reference does not identify a current member. Use a current item reference or '
        'provide content for a new item.'
    ),
    'duplicate_item': 'Keep each old item at most once in the replacement checklist.',
    'active_limit': 'Only one item can be in progress at a time.',
    'reading_copy_unavailable': 'The full reading copy is unavailable. Shorten new items, keep retained items by reference, and retry.',
}


_INLINE_CONTENT_CHARS = 1_600


def _todo_task_id(trace: InteractionTrace) -> TurnId:
    binding = task_binding(trace)
    return binding.turn_id if binding is not None else trace.turn_id


def _scoped_snapshots(trace: InteractionTrace, journal: TaskHistorySource) -> tuple[TodoSnapshot, ...]:
    task_id = _todo_task_id(trace)
    sources = (trace,)
    if trace.turn_id != task_id:
        sources += tuple(source for source in journal.read_frozen_history(trace) if source.turn_id != trace.turn_id)
    return tuple(todo for source in sources
                 if (source.principal, source.session_id, source.source_platform)
                 == (trace.principal, trace.session_id, trace.source_platform)
                 for todo in source.todo_revisions if todo.ref.task_turn_id == task_id)


def todo_for_turn(trace: InteractionTrace, journal: TaskHistorySource) -> TodoSnapshot | None:
    """A nearby Turn belongs to a checklist only through the committed task binding."""
    if trace.todo is not None and trace.todo.ref.task_turn_id == _todo_task_id(trace):
        return trace.todo
    return max(_scoped_snapshots(trace, journal), key=lambda todo: todo.ref.revision, default=None)


def active_todo_item(todo: TodoSnapshot | None) -> TodoItemRef | None:
    return todo.active_ref if todo is not None else None


def readable_todo_artifact_refs(trace: InteractionTrace, journal: TaskHistorySource) -> tuple[ResourceRef, ...]:
    return tuple(todo.artifact_ref for todo in _scoped_snapshots(trace, journal) if todo.artifact_ref is not None)


def todo_history_node(todo: TodoSnapshot, trace: InteractionTrace, journal: TaskHistorySource) -> HistoryNode | None:
    if todo.ref.task_turn_id != _todo_task_id(trace):
        return None
    source = trace if trace.turn_id == todo.ref.writer_turn_id else next(
        (item for item in journal.read_frozen_history(trace) if item.turn_id == todo.ref.writer_turn_id), None)
    if source is None or (source.principal, source.session_id, source.source_platform) != (
            trace.principal, trace.session_id, trace.source_platform):
        return None
    for step in source.main_steps:
        if not step.consumed:
            continue
        for disposition in step.dispositions:
            if disposition.todo_ref == todo.ref:
                return HistoryNode(turn_id=source.turn_id, kind="result", step_no=step.step_no,
                                   call_id=disposition.call_id)
    return None


def _list_json(todo: TodoSnapshot, *, include_all_content: bool) -> str:
    return json.dumps({
        "todo_ref": todo.ref.model_dump(mode="json"),
        "todos": [{"ref": todo.item_ref(item).model_dump(mode="json"), "status": item.status,
                   **({"content": item.content} if include_all_content or item.status == "in_progress" else {})}
                  for item in todo.items],
    }, ensure_ascii=False, separators=(",", ":"))


def render_todo_receipt(todo: TodoSnapshot) -> str:
    text = _list_json(todo, include_all_content=todo.artifact_ref is None)
    if todo.artifact_ref is not None:
        text += "\n" + TODO_SNAPSHOT_PATH_TEXT.format(path=artifact_file_path(todo.artifact_ref))
    return text


def render_todo_recovery(todo: TodoSnapshot) -> str:
    return TODO_RECOVERY_TEXT.render(checklist=render_todo_receipt(todo))


def _reading_copy(todo: TodoSnapshot, trace: InteractionTrace, artifacts: InteractionArtifactPort) -> ResourceRef:
    text = _list_json(todo, include_all_content=True)
    content_digest = sha256(text.encode("utf-8")).hexdigest()
    identity = f"{todo.ref.list_id}:{todo.ref.revision}:{content_digest}"
    return artifacts.write_generated(owner=trace.principal,
        execution_scope=ExecutionScope(principal=trace.principal, session_id=trace.session_id,
                                       turn_id=trace.turn_id, task_id=todo.ref.task_turn_id),
        producer_key=f"todo:{identity}", producer_ref=f"{trace.turn_id}:todo:{identity}",
        kind="todo_snapshot", content=text, content_digest=content_digest,
        source_artifact_refs=(), evidence_refs=())


def todo_write_tool(artifacts: InteractionArtifactPort | None, history: TaskHistorySource) -> ControlTool:
    def reject(call: ControlToolCall, reason: str) -> ControlToolResult:
        return ControlToolResult(feedback=DecisionFeedback(action_id=call.call_id, reason_code=f"todo_{reason}",
            message=TODO_ERRORS[reason], repairable_fields=("todos",)))

    def settle(call: ControlToolCall, context: ControlToolContext) -> ControlToolResult:
        trace = context.trace
        current = todo_for_turn(trace, history)
        bound = context.composition.todo_ref if context.composition is not None else None
        try:
            todo = replace_todos(cast(TodoWriteArguments, call.arguments), task_turn_id=_todo_task_id(trace),
                                 writer_turn_id=trace.turn_id, current=current, bound=bound)
        except TodoWriteRefused as failure:
            return reject(call, failure.reason)
        if todo is not current and sum(len(item.content) for item in todo.items) > _INLINE_CONTENT_CHARS:
            if artifacts is None:
                return reject(call, "reading_copy_unavailable")
            todo = todo.model_copy(update={"artifact_ref": _reading_copy(todo, trace, artifacts)})
        return ControlToolResult(change=todo,
            disposition=ModelCallDisposition(call_id=call.call_id, operation="todo_write", status="accepted",
                                             todo_ref=todo.ref))

    return ControlTool(control_definition("todo_write", "todo_write", TODO_DESCRIPTION,
        TodoWriteArguments.model_json_schema(), failure="provider_action_todo_payload_invalid"),
        TodoWriteArguments, settle, planning_safe=False, available_in_job=True)
