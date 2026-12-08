"""Fold the immutable history edits of a frozen conversation branch."""

from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256

from .errors import ConversationOperationConflict
from .history_models import HistoryActivation, HistoryNode, HistoryPrune, HistorySummaryLayout
from .models import InteractionTrace


def history_digest_text(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def step_nodes(turn_id: str, step_no: int, call_ids: Sequence[str]) -> tuple[HistoryNode, ...]:
    return (HistoryNode(turn_id=turn_id, kind="assistant", step_no=step_no),
            *(HistoryNode(turn_id=turn_id, kind="result", step_no=step_no, call_id=key) for key in call_ids))


def trace_nodes(trace: InteractionTrace) -> tuple[HistoryNode, ...]:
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
class HistoryFold:
    nodes: dict[str, HistoryNode]
    order: list[HistoryNode]
    replaced_by: dict[HistoryNode, HistoryNode]
    source_refs: dict[HistoryNode, tuple[HistoryNode, ...]]
    pruned: dict[HistoryNode, HistoryPrune]
    summary: HistorySummaryLayout | None
    digest: str

    def hides(self, node: HistoryNode) -> bool:
        effective = self.effective(node)
        return effective != node and effective.kind == "summary"

    def active(self, node: HistoryNode) -> bool:
        if node.kind == "placeholder":
            return (self.summary is not None and node.turn_id == self.summary.node.turn_id
                    and node.created_revision == self.summary.node.created_revision)
        return node not in self.replaced_by

    def effective(self, node: HistoryNode) -> HistoryNode:
        while node in self.replaced_by:
            node = self.replaced_by[node]
        return node

    def __contains__(self, node: HistoryNode) -> bool:
        return self.nodes.get(node.id) == node


def fold_history(
    branch: Sequence[InteractionTrace], *, candidate: HistoryActivation | None = None,
) -> HistoryFold:
    """Use explicit direct targets. Only source Turns in this frozen branch can contribute edits."""
    by_id = {source.turn_id: source for source in branch}
    if len(by_id) != len(branch):
        raise ConversationOperationConflict("模型历史分支包含重复轮次")
    order = [node for source in branch for node in trace_nodes(source)]
    fold = HistoryFold({node.id: node for node in order}, order, {}, {}, {}, None, history_digest_text(""))
    for i, turn in enumerate(branch):
        legal = {source.turn_id for source in branch[:i + 1]}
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
    return fold


def _apply(fold: HistoryFold, turn_id: str, edit: HistoryActivation, legal: set[str]) -> None:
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
