"""Parse the committed source map against the immutable model request."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
import json
from typing import Literal

from pydantic import ValidationError

from personal_agent.capabilities.contracts.model import ModelRuntimeFeedback, ModelToolExchange

from ..errors import ConversationOperationConflict, ConversationOriginalMissing
from ..history_fold import HistoryFold, fold_history, trace_nodes
from ..history_models import HistoryBlockBinding, HistoryNode, HistoryTurnPosition
from ..models import InteractionTrace, ModelDecisionRecord, StoredModelRequest


ModelRequestReader = Callable[[str, ModelDecisionRecord], StoredModelRequest]
RevisionReader = Callable[[str, int], InteractionTrace | None]
RequestEvidence = Literal["available", "missing", "corrupt", "unavailable"]
Section = Literal["messages", "model_history"]


@dataclass(frozen=True, slots=True)
class RequestPart:
    section: Section
    index: int
    part: str | None
    text: str
    call_id: str | None = None

    @property
    def position(self) -> tuple[Section, int, str | None]:
        return self.section, self.index, self.part


@dataclass(frozen=True, slots=True)
class BoundRequestPart:
    part: RequestPart
    binding: HistoryBlockBinding | None

    @property
    def sources(self) -> tuple[HistoryNode, ...]:
        return self.binding.sources if self.binding is not None else ()


@dataclass(frozen=True, slots=True)
class FrozenRequestHistory:
    branch: tuple[InteractionTrace, ...]
    fold: HistoryFold
    parts: tuple[BoundRequestPart, ...]

    def summarized_parts(self) -> dict[HistoryNode, BoundRequestPart]:
        """Follow only summaries whose text is present in this exact request."""
        result: dict[HistoryNode, BoundRequestPart] = {}
        for item in self.parts:
            if item.binding is None or item.binding.role != "summary_body":
                continue
            pending = list(item.sources)
            while pending:
                node = pending.pop()
                if node not in result:
                    result[node] = item
                    pending.extend(self.fold.source_refs.get(node, ()))
        return result


def read_request(
    load: ModelRequestReader, turn_id: str, record: ModelDecisionRecord,
) -> tuple[StoredModelRequest | None, RequestEvidence]:
    try:
        original = load(turn_id, record)
        if (original.request_digest != record.request.request_digest or original.operation != record.operation
                or original.context_projection_ref != record.request.context_projection_ref
                or original.consumer_key != record.request.consumer_key):
            raise ConversationOperationConflict("冻结请求的指纹或调用身份不匹配")
        return original, "available"
    except (FileNotFoundError, KeyError, ConversationOriginalMissing):
        return None, "missing"
    except (ConversationOperationConflict, ValidationError, UnicodeError):
        return None, "corrupt"
    except OSError:
        return None, "unavailable"


def request_parts(original: StoredModelRequest) -> Iterator[RequestPart]:
    for i, message in enumerate(original.messages):
        content = message.get("content", "")
        yield RequestPart("messages", i, None, content if isinstance(content, str) else json.dumps(content, ensure_ascii=False))
    for i, entry in enumerate(original.model_history):
        for ordinal, text in enumerate(entry.context_before):
            yield RequestPart("model_history", i, f"context:{ordinal}", text)
        if isinstance(entry, ModelToolExchange):
            tool_calls = entry.assistant.payload.get("tool_calls") or ()
            assistant = "\n".join(filter(None, (entry.assistant.visible_text,
                json.dumps(tool_calls, ensure_ascii=False, separators=(",", ":")) if tool_calls else None)))
            yield RequestPart("model_history", i, "assistant", assistant)
            for ordinal, receipt in enumerate(entry.results):
                yield RequestPart("model_history", i, f"result:{ordinal}", receipt.content, receipt.call_id)
            for ordinal, text in enumerate(entry.runtime_feedback):
                yield RequestPart("model_history", i, f"feedback:{ordinal}", text)
        else:
            content = entry.feedback if isinstance(entry, ModelRuntimeFeedback) else entry.user_text
            yield RequestPart("model_history", i, None, content)


def bind_request_history(
    trace: InteractionTrace, record: ModelDecisionRecord, original: StoredModelRequest, load_revision: RevisionReader | None,
) -> FrozenRequestHistory:
    binding = record.history
    if binding is None:
        if record.step_no is not None:
            raise ConversationOriginalMissing("主模型调用的历史来源映射缺失")
        return FrozenRequestHistory((), fold_history(()), tuple(BoundRequestPart(part, None) for part in request_parts(original)))
    if load_revision is None:
        raise ConversationOriginalMissing("调用绑定的历史修订无法读取")

    def read_position(position: HistoryTurnPosition) -> InteractionTrace:
        source = load_revision(position.turn_id, position.revision)
        if source is None:
            raise ConversationOriginalMissing("调用绑定的历史修订缺失")
        if (source.turn_id, source.revision, source.principal, source.session_id) != (
                position.turn_id, position.revision, trace.principal, trace.session_id):
            raise ConversationOperationConflict("调用历史超出授权会话或固定修订")
        return source

    branch = tuple(read_position(pos) for pos in binding.position)
    if (not branch or branch[-1].turn_id != trace.turn_id or branch[-1].revision > trace.revision
            or not any(candidate.invocation_id == record.invocation_id and candidate.history == binding
                       and candidate.request == record.request for candidate in branch[-1].model_decisions)):
        raise ConversationOperationConflict("冻结请求的历史位置未登记本次调用")
    fold = fold_history(branch)
    if fold.digest != binding.activation_digest:
        raise ConversationOperationConflict("请求的历史替换位置不匹配")
    for reference in binding.context_origins:
        for candidate in trace_nodes(read_position(reference)):
            if candidate.kind == "user":
                fold.nodes[candidate.id] = candidate
    coordinates = {(item.section, item.index, item.part): item for item in binding.blocks}
    if len(coordinates) != len(binding.blocks) or any(node not in fold for item in binding.blocks for node in item.sources):
        raise ConversationOperationConflict("请求指向重复或无法定位的历史区块")

    parts = tuple(BoundRequestPart(part, coordinates.get(part.position)) for part in request_parts(original))
    if coordinates.keys() - {row.part.position for row in parts}:
        raise ConversationOperationConflict("历史来源的请求区块不存在")
    for row in parts:
        if row.part.call_id is not None and row.binding is None:
            raise ConversationOriginalMissing("冻结请求缺少原生结果的来源")
        if row.binding is not None:
            _validate_binding(row, coordinates, fold)
    return FrozenRequestHistory(branch, fold, parts)


def _validate_binding(
    row: BoundRequestPart, coordinates: dict[tuple[Section, int, str | None], HistoryBlockBinding], fold: HistoryFold,
) -> None:
    part, binding = row.part, row.binding
    if binding.role == "summary_body":
        if part.call_id is not None or len(row.sources) != 1 or row.sources[0].kind != "summary" or not fold.active(row.sources[0]):
            raise ConversationOperationConflict("冻结摘要区块与有效历史版本不匹配")
        return
    if part.call_id is None:
        if binding.role != "source":
            raise ConversationOperationConflict("调用结果绑定到非结果区块")
        return
    assistant = coordinates.get(("model_history", part.index, "assistant"))
    if assistant is None or len(assistant.sources) != 1 or assistant.sources[0].kind != "assistant":
        raise ConversationOriginalMissing("冻结请求缺少原生交换的助手来源")
    origin = assistant.sources[0]
    if binding.role == "protocol_repair":
        if row.sources != (origin,):
            raise ConversationOperationConflict("协议修复占位与原助手不匹配")
        return
    if binding.role not in {"tool_result", "tool_feedback"} or len(row.sources) != 1:
        raise ConversationOperationConflict("当前原生结果缺少明确的角色")
    receipt = row.sources[0]
    if ((receipt.kind, receipt.turn_id, receipt.step_no, receipt.call_id) != ("result", origin.turn_id, origin.step_no, part.call_id)
            or not fold.active(receipt)):
        raise ConversationOperationConflict("冻结结果与原调用或有效结果版本不匹配")
