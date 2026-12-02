"""Read the authorized execution history on a frozen conversation branch."""

from collections.abc import Sequence
from typing import Protocol

from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal

from .errors import ConversationOperationNotFound
from .models import ActionObservation, InteractionTrace, SessionId


class TaskHistorySource(Protocol):
    def read_frozen_history(self, trace: InteractionTrace) -> tuple[InteractionTrace, ...]: ...

    def session_runs(
        self, *, principal: AuthenticatedPrincipal, session_id: SessionId,
    ) -> tuple[InteractionTrace, ...]: ...


def analysis_traces(trace: InteractionTrace, source: TaskHistorySource) -> tuple[InteractionTrace, ...]:
    if trace.bash_authorization_digest is None:
        return (trace,)
    candidates = tuple(item for item in source.session_runs(principal=trace.principal, session_id=trace.session_id)
                       if item.bash_authorization_digest is not None)
    if any(item.bash_authorization_digest != trace.bash_authorization_digest for item in candidates):
        raise PermissionError("同一分析对话不能更换授权身份并重置额度")
    if not any(item.turn_id == trace.turn_id for item in candidates):
        raise ConversationOperationNotFound("分析运行尚未提交至Journal")
    return candidates


def task_traces(trace: InteractionTrace, source: TaskHistorySource) -> tuple[InteractionTrace, ...]:
    """Ordered predecessors and the current turn within the original execution binding."""
    if trace.bash_authorization_digest is not None:
        analysis_traces(trace, source)
    candidates = source.read_frozen_history(trace)
    return tuple(item for item in candidates if (
        item.bash_authorization_digest == trace.bash_authorization_digest
        and item.deployment_digest == trace.deployment_digest
        and item.answer_protocol_version == trace.answer_protocol_version
        and item.answer_result_binding == trace.answer_result_binding
    ))


def task_observations(previous: tuple[InteractionTrace, ...]) -> tuple[ActionObservation, ...]:
    """Recover observed tool results from their original turns."""
    observations: list[ActionObservation] = []
    for source in previous:
        owned = {item.action_id for item in source.accepted_tool_requests}
        owned.update(call_id for decision in source.model_decisions
                     if decision.assistant is not None
                     for call_id in decision.assistant.call_ids)
        observations.extend(item for item in source.inputs if isinstance(item, ActionObservation)
                            and item.action_id in owned)
    return tuple(observations)


def task_message_indices(trace: InteractionTrace, previous: Sequence[InteractionTrace]) -> tuple[int, ...]:
    return tuple(index for turn in previous for index in (len(turn.messages) - 1, len(turn.messages))) + (
        len(trace.messages) - 1,
    )
