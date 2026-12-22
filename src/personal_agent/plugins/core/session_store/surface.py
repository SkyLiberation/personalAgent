"""Build a session surface privately and publish only a validated, immutable snapshot."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.history_models import (
    HistoryActivation, HistoryNode, HistoryPrune, HistorySummaryLayout, HistoryTurnPosition,
)
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.plugins.core.session.surface import ConversationSlot, SessionSurface, history_digest_text, step_nodes


def _trace_nodes(trace: InteractionTrace) -> tuple[HistoryNode, ...]:
    nodes = [HistoryNode(turn_id=trace.turn_id, kind="user")]
    if trace.direct_goal_command is not None:
        nodes.append(HistoryNode(turn_id=trace.turn_id, kind="goal_command"))
    steps = [
        node for record in trace.model_decisions
        if record.step_no is not None and record.consumed and record.assistant is not None
        for node in step_nodes(trace.turn_id, record.step_no, record.assistant.call_ids)
    ]
    steps.extend(HistoryNode(turn_id=trace.turn_id, kind="question_answer", step_no=item.step_no,
                             call_id=item.call_id) for item in trace.questions if item.answer is not None)
    steps.extend(HistoryNode(turn_id=trace.turn_id, kind="steer", step_no=message.after_step,
                             call_id=message.client_request_id) for message in trace.steering)
    nodes.extend(sorted(steps, key=lambda node: node.step_no))
    nodes.extend(HistoryNode(turn_id=trace.turn_id, kind="feedback", ordinal=index)
                 for index in range(len(trace.inputs)))
    if trace.final_message is not None:
        nodes.append(HistoryNode(turn_id=trace.turn_id, kind="answer"))
    return tuple(nodes)


@dataclass(slots=True)
class _SurfaceState:
    nodes: dict[str, HistoryNode]
    order: list[HistoryNode]
    replaced_by: dict[HistoryNode, HistoryNode]
    source_refs: dict[HistoryNode, tuple[HistoryNode, ...]]
    pruned: dict[HistoryNode, HistoryPrune]
    summary: HistorySummaryLayout | None
    digest: str

    def __contains__(self, node: HistoryNode) -> bool:
        return self.nodes.get(node.id) == node


def replay_surface(
    branch: Sequence[InteractionTrace], *, candidate: HistoryActivation | None = None,
    context_origins: Sequence[InteractionTrace] = (),
) -> SessionSurface:
    """Replay a frozen branch. Additional user origins can be cited, never edited."""
    if not branch and (candidate is not None or context_origins):
        raise ConversationOperationConflict("空历史分支不能应用替换或引用其他轮次")
    if len({turn.turn_id for turn in branch}) != len(branch):
        raise ConversationOperationConflict("模型历史分支包含重复轮次")
    if branch:
        owner = branch[-1]
        if any((turn.principal, turn.session_id) != (owner.principal, owner.session_id)
               for turn in (*branch, *context_origins)):
            raise ConversationOperationConflict("模型历史分支超出当前会话")
    order = [node for source in branch for node in _trace_nodes(source)]
    fold = _SurfaceState({node.id: node for node in order}, order, {}, {}, {}, None, history_digest_text(""))
    legal: set[str] = set()
    for i, turn in enumerate(branch):
        legal.add(turn.turn_id)
        previous_revision = 1
        edits = turn.history_activations
        if i == len(branch) - 1 and candidate is not None:
            edits = (*edits, candidate)
        for edit in edits:
            max_revision = turn.revision + (edit is candidate)
            if edit.predecessor != fold.digest or not previous_revision < edit.revision <= max_revision:
                raise ConversationOperationConflict("模型历史替换的前驱已经变化")
            _apply(fold, turn.turn_id, edit, legal)
            fold.digest = history_digest_text(fold.digest + edit.model_dump_json())
            previous_revision = edit.revision
    conversation: list[ConversationSlot] = []
    for origin in context_origins:
        user = HistoryNode(turn_id=origin.turn_id, kind="user")
        fold.nodes[user.id] = user
        conversation.append(ConversationSlot(origin.messages[-1], user))
    conversation.extend(_conversation_slots(branch))
    return SessionSurface(
        position=tuple(HistoryTurnPosition(turn_id=t.turn_id, revision=t.revision) for t in branch),
        context_origins=tuple(HistoryTurnPosition(turn_id=t.turn_id, revision=t.revision) for t in context_origins),
        conversation=tuple(conversation),
        nodes=tuple(fold.order), by_id=MappingProxyType(fold.nodes),
        replaced_by=MappingProxyType(fold.replaced_by), source_refs=MappingProxyType(fold.source_refs),
        pruned=MappingProxyType(fold.pruned), summary=fold.summary, activation_digest=fold.digest,
    )


def _conversation_slots(branch: Sequence[InteractionTrace]) -> Iterator[ConversationSlot]:
    """The frozen tail owns the delivered prefix, including each predecessor's answer."""
    if not branch:
        return
    messages = branch[-1].messages
    for i, turn in enumerate(branch):
        start = len(turn.messages) - 1
        if start < 0 or start >= len(messages) or (i < len(branch) - 1 and start + 1 >= len(messages)):
            raise ConversationOperationConflict("会话消息位置超出冻结的交付历史")
        yield ConversationSlot(messages[start], HistoryNode(turn_id=turn.turn_id, kind="user"), start)
        if i < len(branch) - 1:
            yield ConversationSlot(messages[start + 1], HistoryNode(turn_id=turn.turn_id, kind="answer"), start + 1)


def _apply(fold: _SurfaceState, turn_id: str, edit: HistoryActivation, legal: set[str]) -> None:
    targets = tuple(item.target for item in edit.pruning) + (edit.summary.targets if edit.summary else ())
    if (not targets or len(set(targets)) != len(targets)
            or any(node.turn_id not in legal or node not in fold or node in fold.replaced_by for node in targets)):
        raise ConversationOperationConflict("模型历史替换目标不在当前有效分支")
    for prune in edit.pruning:
        before, after = prune.target, prune.replacement
        if (before.kind != "result" or after != before.model_copy(update={"created_revision": edit.revision})
                or prune.source_digest == prune.shortened_digest
                or history_digest_text(prune.shortened_text) != prune.shortened_digest or after in fold):
            raise ConversationOperationConflict("工具回执替换与原调用不匹配")
        fold.nodes[after.id] = after
        fold.replaced_by[before] = after
        fold.source_refs[after] = (before,)
        fold.pruned[before] = prune
    if edit.pruning:
        variants = {item.target: item.replacement for item in edit.pruning}
        fold.order[:] = (variants.get(node, node) for node in fold.order)
    if summary := edit.summary:
        if (summary.node != HistoryNode(turn_id=turn_id, kind="summary", created_revision=edit.revision)
                or summary.node in fold or any(node.turn_id not in legal or node not in fold for node in summary.sources)
                or any(key not in legal for key in summary.answer_slots)
                or (summary.partial_turn is not None and summary.partial_turn not in legal)):
            raise ConversationOperationConflict("历史摘要来源超出当前有效分支")
        target_set = frozenset(summary.targets)
        if tuple(node for node in fold.order if node in target_set) != summary.targets:
            raise ConversationOperationConflict("历史摘要的直接替换顺序不匹配")
        fold.nodes[summary.node.id] = summary.node
        for ordinal, key in enumerate(summary.answer_slots):
            if summary.partial_turn is None and ordinal == len(summary.answer_slots) - 1:
                continue
            placeholder = HistoryNode(turn_id=turn_id, kind="placeholder", created_revision=edit.revision, ordinal=ordinal)
            fold.nodes[placeholder.id] = placeholder
            fold.source_refs[placeholder] = (HistoryNode(turn_id=key, kind="answer"), summary.node)
        fold.source_refs[summary.node] = summary.sources
        for node in summary.targets:
            fold.replaced_by[node] = summary.node
        anchor = summary.targets[-1]
        fold.order[:] = (summary.node if node == anchor else node
                         for node in fold.order if node == anchor or node not in target_set)
        fold.summary = summary
