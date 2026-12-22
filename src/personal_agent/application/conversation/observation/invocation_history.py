"""Authorized read projection for one registered model invocation."""

from collections import defaultdict, deque
from typing import Literal

from pydantic import BaseModel, ValidationError

from personal_agent.kernel.prompt_registry import PromptCatalog

from ..errors import ConversationOperationConflict, ConversationOperationNotFound, ConversationOriginalMissing
from ..history_models import HistoryBlockRole, HistoryNode, HistoryTurnPosition
from ..context_materialization import materialize_interaction_inputs
from ..interaction_projection import project_interaction_inputs, render_interaction_input
from ..model_history import decision_input_indices, input_identity, render_control_disposition
from ..models import InteractionTrace, ModelDecisionRecord, StoredModelRequest
from .frozen_request import (
    ModelRequestReader, RequestEvidence, RevisionReader, bind_request_history, read_request,
)


class HistoryNodeView(BaseModel):
    id: str
    turn_id: str
    kind: str
    step_no: int | None
    call_id: str | None
    active: bool


class HistoryBlockView(BaseModel):
    section: Literal["messages", "model_history"]
    index: int
    part: str | None
    role: HistoryBlockRole | None = None
    sources: tuple[str, ...] = ()
    excerpt: str | None = None


class HistoryRelation(BaseModel):
    node: HistoryNodeView
    replaced_by: str | None
    chain: tuple[str, ...]
    replaces: tuple[str, ...]
    source_refs: tuple[str, ...]
    referenced_by: tuple[str, ...]
    excerpt: str | None = None


class InvocationHistoryView(BaseModel):
    turn_id: str
    invocation_id: str
    request_digest: str
    status: Literal["available", "missing", "conflict", "unavailable"]
    position: tuple[HistoryTurnPosition, ...] = ()
    nodes: tuple[HistoryNodeView, ...] = ()
    blocks: tuple[HistoryBlockView, ...] = ()
    matches: tuple[HistoryBlockView, ...] = ()
    relation: HistoryRelation | None = None


def _excerpt(text: str, around: int = 0) -> str:
    start = max(0, around - 160)
    end = min(len(text), start + 540)
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


class InvocationHistory:
    def __init__(self, revision: RevisionReader, request: ModelRequestReader, prompts: PromptCatalog) -> None:
        self._revision = revision
        self._request = request
        self._prompts = prompts

    def read(self, trace: InteractionTrace, invocation_id: str, *, node: str | None,
             search: str | None) -> InvocationHistoryView:
        record = next((item for item in trace.model_decisions if item.invocation_id == invocation_id), None)
        if record is None:
            raise ConversationOperationNotFound("模型调用不存在")
        binding = record.history
        options = dict(turn_id=trace.turn_id, invocation_id=invocation_id, request_digest=record.request.request_digest,
                       position=binding.position if binding is not None else ())
        originals: dict[tuple[str, str], tuple[StoredModelRequest | None, RequestEvidence]] = {}

        def load(turn_id: str, decision: ModelDecisionRecord):
            key = (turn_id, decision.invocation_id)
            if key not in originals:
                originals[key] = read_request(self._request, turn_id, decision)
            return originals[key]

        original, evidence = load(trace.turn_id, record)
        if original is None:
            return InvocationHistoryView(**options, status="conflict" if evidence == "corrupt" else evidence)
        try:
            history = bind_request_history(trace, record, original, self._revision)
            return self._project(history, node, search, options, load)
        except (FileNotFoundError, ConversationOriginalMissing):
            return InvocationHistoryView(**options, status="missing")
        except (ConversationOperationConflict, ValidationError, UnicodeDecodeError):
            return InvocationHistoryView(**options, status="conflict")
        except OSError:
            return InvocationHistoryView(**options, status="unavailable")

    def _node_excerpt(self, node: HistoryNode, branch: tuple[InteractionTrace, ...], load) -> str | None:
        turn = next((source for source in branch if source.turn_id == node.turn_id), None)
        if turn is None:
            return None
        if node.kind == "user":
            return _excerpt(turn.messages[-1].content)
        if node.kind == "question_answer":
            answer = next((item.answer for item in turn.questions if item.call_id == node.call_id), None)
            return _excerpt(answer) if answer is not None else None
        if node.kind == "answer" and turn.final_message is not None:
            return _excerpt(turn.final_message.message)
        if node.kind == "summary":
            edit = next(item for item in turn.history_activations if item.revision == node.created_revision)
            if edit.summary is not None:
                return _excerpt(edit.summary.checkpoint.working_summary)
        if node.kind == "result" and node.created_revision:
            variant = next((prune for source in branch for edit in source.history_activations
                            for prune in edit.pruning if prune.replacement == node), None)
            if variant is not None:
                return _excerpt(variant.shortened_text)
        for source in branch:
            for record in source.model_decisions:
                if record.history is None or not any(node in block.sources for block in record.history.blocks):
                    continue
                original, _ = load(source.turn_id, record)
                if original is None:
                    continue
                try:
                    history = bind_request_history(source, record, original, self._revision)
                except (ConversationOriginalMissing, ConversationOperationConflict, ValidationError, UnicodeError, OSError):
                    continue
                for row in history.parts:
                    if row.binding is not None and row.binding.role != "protocol_repair" and node in row.sources:
                        return _excerpt(row.part.text)
        if node.kind != "result":
            return None
        record = next((item for item in turn.main_steps if item.step_no == node.step_no), None)
        if record is None:
            return None
        for index in reversed(decision_input_indices(turn, record)):
            observation = turn.inputs[index]
            if (key := input_identity(observation)) is not None and key.action_id == node.call_id:
                bounded = materialize_interaction_inputs((observation,), prompts=self._prompts)
                projected, = project_interaction_inputs(bounded)
                return _excerpt(render_interaction_input(projected, prompts=self._prompts, native_tool_result=True))
        if (disposition := next((item for item in record.dispositions if item.call_id == node.call_id), None)) is not None:
            return _excerpt(render_control_disposition(disposition, prompts=self._prompts, trace=turn))
        return None

    def _project(self, history, node, search, options, load) -> InvocationHistoryView:
        surface = history.surface
        replaced = defaultdict(list)
        referenced = defaultdict(list)
        for before, after in surface.replaced_by.items():
            replaced[after].append(before)
        for after, sources in surface.source_refs.items():
            for before in sources:
                referenced[before].append(after)
        selected = deque(item for row in history.parts for item in row.sources)
        allowed = set(selected)
        while selected:
            item = selected.popleft()
            neighbors = (*replaced[item], *referenced[item], *surface.source_refs.get(item, ()))
            if newer := surface.replaced_by.get(item):
                neighbors = (*neighbors, newer)
            for nearby in neighbors:
                if nearby not in allowed:
                    allowed.add(nearby)
                    selected.append(nearby)

        nodes = {item.id: HistoryNodeView(id=item.id, turn_id=item.turn_id, kind=item.kind, step_no=item.step_no,
            call_id=item.call_id, active=surface.active(item)) for item in surface.by_id.values() if item in allowed}
        relation = None
        if node is not None:
            if node not in nodes:
                raise ConversationOperationNotFound("历史来源不存在")
            item = surface.by_id[node]
            chain = []
            next_node = item
            while (next_node := surface.replaced_by.get(next_node)) is not None:
                chain.append(next_node.id)
            relation = HistoryRelation(node=nodes[node], chain=tuple(chain), replaced_by=chain[0] if chain else None,
                replaces=tuple(ref.id for ref in replaced[item]), source_refs=tuple(ref.id for ref in surface.source_refs.get(item, ())),
                referenced_by=tuple(ref.id for ref in referenced[item]), excerpt=self._node_excerpt(item, history.branch, load))

        blocks = []
        matches = []
        for row in history.parts:
            part = row.part
            sources = tuple(ref.id for ref in row.sources)
            base = HistoryBlockView(section=part.section, index=part.index, part=part.part, sources=sources,
                                    role=row.binding.role if row.binding is not None else None)
            if sources:
                blocks.append(base.model_copy(update={"excerpt": _excerpt(part.text)}) if node in sources else base)
            if search is not None and (at := part.text.find(search)) >= 0 and len(matches) < 50:
                matches.append(base.model_copy(update={"excerpt": _excerpt(part.text, at)}))
        return InvocationHistoryView(**options, status="available", nodes=tuple(nodes.values()), blocks=tuple(blocks),
                                     matches=tuple(matches), relation=relation)
