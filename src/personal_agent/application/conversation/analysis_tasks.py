"""Read the authorized execution history on a frozen conversation branch."""

from collections.abc import Callable, Sequence
from typing import Protocol

from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal

from .deferred_results import parent_task
from .errors import ConversationOperationNotFound
from .artifact_sources import input_resource_refs
from .history_models import HistoryNode
from .models import ActionObservation, ArtifactSourceInput, DelegatedTurnSource, InteractionInput, InteractionTrace, SessionId
from .session_inbox import submitted_turn_id


class TaskHistorySource(Protocol):
    def get(self, turn_id: str) -> InteractionTrace | None: ...

    def child_activations(self, parent: ParentTaskBinding, *, active_only: bool = False) -> tuple[DelegatedTurnSource, ...]: ...

    def read_frozen_history(self, trace: InteractionTrace) -> tuple[InteractionTrace, ...]: ...

    def session_runs(
        self, *, principal: AuthenticatedPrincipal, session_id: SessionId,
    ) -> tuple[InteractionTrace, ...]: ...


def analysis_traces(trace: InteractionTrace, source: TaskHistorySource) -> tuple[InteractionTrace, ...]:
    if trace.bash_authorization_digest is None:
        return (trace,)
    session = source.session_runs(principal=trace.principal, session_id=trace.session_id)
    authorized_origins = {item.turn_id for item in session if item.bash_authorization_digest is not None}
    if any(item.turn_id in authorized_origins and item.bash_authorization_digest != trace.bash_authorization_digest
           for item in session):
        raise PermissionError("同一分析对话不能更换授权身份并重置额度")
    if trace.turn_id not in authorized_origins:
        raise ConversationOperationNotFound("分析运行尚未提交至Journal")
    return tuple(item for item in session if item.turn_id in authorized_origins or (
        item.job_result is not None and item.job_result.origin.turn_id in authorized_origins
    ))


def delegated_trace(
    activation: DelegatedTurnSource, lookup: Callable[[str], InteractionTrace | None],
) -> InteractionTrace | None:
    principal = activation.parent.principal
    child = lookup(submitted_turn_id(principal, activation.child_session_id, activation.activation_id))
    if child is not None and ((child.principal, child.session_id) != (principal, activation.child_session_id)
                              or child.input_source != activation):
        raise PermissionError("子轮次与父任务登记的激活不符")
    return child


def budget_traces(trace: InteractionTrace, source: TaskHistorySource) -> tuple[InteractionTrace, ...]:
    """Include delegated charges without adding other sessions to model-visible history."""
    if trace.bash_authorization_digest is None:
        return (trace,)
    origin = trace
    if isinstance(trace.input_source, DelegatedTurnSource):
        origin = source.get(trace.input_source.parent.turn_id)
        if (origin is None or parent_task(origin) != trace.input_source.parent
                or origin.bash_authorization_digest != trace.bash_authorization_digest):
            raise PermissionError("子轮次的 Bash 额度无法关联原父任务")
    roots = analysis_traces(origin, source)
    children = []
    for root in roots:
        if root.bash_authorization_digest is None:
            continue
        parent = parent_task(root)
        for activation in source.child_activations(parent):
            if (child := delegated_trace(activation, source.get)) is not None:
                children.append(child)
    return (*roots, *children)


def task_traces(trace: InteractionTrace, source: TaskHistorySource) -> tuple[InteractionTrace, ...]:
    """Ordered predecessors and the current turn within the original execution binding."""
    if trace.job_result is not None:
        return (trace,)
    if trace.bash_authorization_digest is not None:
        analysis_traces(trace, source)
    candidates = source.read_frozen_history(trace)
    return tuple(item for item in candidates if (
        item.job_result is None
        and item.bash_authorization_digest == trace.bash_authorization_digest
        and item.deployment_digest == trace.deployment_digest
        and item.answer_protocol_version == trace.answer_protocol_version
        and item.answer_result_binding == trace.answer_result_binding
    ))


def task_observations(previous: tuple[InteractionTrace, ...]) -> tuple[ActionObservation, ...]:
    """Recover observed tool results from their original turns."""
    return tuple(item for source in previous for _, item in _owned_observations(source))


def _owned_observations(trace: InteractionTrace) -> tuple[tuple[int, ActionObservation], ...]:
    calls = {key for record in trace.model_decisions if record.assistant is not None
             for key in record.assistant.call_ids} | {item.action_id for item in trace.accepted_tool_requests}
    return tuple((index, item) for index, item in enumerate(trace.inputs)
                 if isinstance(item, ActionObservation) and item.action_id in calls)


def history_input_sources(
    trace: InteractionTrace, previous: Sequence[InteractionTrace], inputs: Sequence[InteractionInput],
) -> tuple[tuple[HistoryNode, InteractionInput], ...]:
    """Preserve exact positions through materialization, including reused provider call IDs."""
    inherited = []
    known_refs = set(input_resource_refs(inputs))
    for turn in previous:
        owned = {index for index, _ in _owned_observations(turn)}
        for index, item in enumerate(turn.inputs):
            if index in owned:
                inherited.append((HistoryNode(turn_id=turn.turn_id, kind="feedback", ordinal=index), item))
            elif isinstance(item, ArtifactSourceInput) and item.resource.resource_ref not in known_refs:
                inherited.append((HistoryNode(turn_id=turn.turn_id, kind="feedback", ordinal=index), item))
                known_refs.add(item.resource.resource_ref)
    return (*inherited, *((HistoryNode(turn_id=trace.turn_id, kind="feedback", ordinal=index), item)
                          for index, item in enumerate(inputs)))


def task_message_indices(trace: InteractionTrace, previous: Sequence[InteractionTrace]) -> tuple[int, ...]:
    return tuple(index for turn in previous for index in (len(turn.messages) - 1, len(turn.messages))) + (
        len(trace.messages) - 1,
    )
