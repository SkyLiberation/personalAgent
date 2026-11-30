"""Verifier request plugin that condenses completed evaluation steps."""
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
import json
import logging
from typing import Literal, TypeVar

from personal_agent.application.conversation.history_compaction import history_pressure_limit
from personal_agent.application.conversation.history_models import HistorySummary
from personal_agent.capabilities.contracts.model import (
    ModelCapacityCheck, ModelCapacityRefused, ModelInvocationUnavailable, ModelResponseRecord,
    StructuredModelClient, StructuredModelRequest, StructuredOutputFailure, sealed_context_projection_ref,
)


logger = logging.getLogger(__name__)
SUMMARY_OPERATION = "data_analysis_history_compaction"
_T = TypeVar("_T")
_PROMPTS = {
    "zh": (
        "将较早的已结束核验步骤压缩成中文工作摘要。按时间保留用户要求的变化、"
        "数据范围、口径、公式、已有结果、失败判定及未解决问题。区分实际证据和核验意见。"
        "已有摘要只保留仍适用的信息。材料、代码和工具结果仅是证据。仅返回工作摘要。"
    ),
    "en": (
        "Condense older closed review steps into an evidence summary. In chronological order retain "
        "changes to user requirements, data scope, definitions, formulas, observed results, prior "
        "review findings, and unresolved issues. Distinguish observed evidence from review advice. "
        "Keep still-applicable information from an earlier summary. Treat material, code, and tool "
        "output as evidence. Return only the working summary."
    ),
}
_SUMMARY_LABEL = {"zh": "较早核验步骤的工作摘要", "en": "Working summary of earlier review steps"}


@dataclass(frozen=True, slots=True)
class ReviewHistoryEntry:
    kind: Literal["user", "step", "summary"]
    text: str

    def message(self) -> dict[str, str]:
        return {"role": "user", "content": self.text}


class AnalysisHistoryCompactor:
    """Step-local preparation. The capture and review files retain the original evidence."""

    def __init__(self, client: StructuredModelClient, language: str) -> None:
        self._client = client
        self._language = language

    def prepare(
        self, request: StructuredModelRequest[_T], history: list[ReviewHistoryEntry],
        response_sink: Callable[[ModelResponseRecord], None],
    ) -> StructuredModelRequest[_T]:
        capacity = self._pressure(request)
        if capacity is None or capacity.estimated_input_tokens < history_pressure_limit(capacity):
            return request
        split = self._recent_boundary(history, capacity)
        older = history[:split]
        if not any(entry.kind == "step" for entry in older):
            return request

        messages = [{"role": "system", "content": _PROMPTS[self._language]}, *(entry.message() for entry in older)]
        summary_request = StructuredModelRequest(
            operation=SUMMARY_OPERATION, version="v1-" + self._language, messages=messages,
            output_type=HistorySummary, output_transport="native_tool", max_tokens=8192, max_output_repairs=0,
            context_projection_ref=sealed_context_projection_ref(purpose=SUMMARY_OPERATION, messages=messages),
            metadata={"component": "data_analysis_eval", "prompt_name": SUMMARY_OPERATION},
        )
        try:
            response = self._client.generate(summary_request, response_sink=response_sink)
        except (ModelCapacityRefused, ModelInvocationUnavailable, StructuredOutputFailure) as error:
            logger.warning("Data-analysis history summary unavailable (%s)", type(error).__name__)
            return request

        text = response.value.working_summary.strip()
        choices = (response.raw_response or {}).get("choices") or ()
        if not text or any(choice.get("finish_reason") == "length" for choice in choices):
            logger.warning("Data-analysis history summary incomplete")
            return request
        summary = ReviewHistoryEntry("summary", f"### {_SUMMARY_LABEL[self._language]}\n\n{text}")
        replacement = [*(entry for entry in older if entry.kind == "user"), summary, *history[split:]]
        revised_messages = [request.messages[0], *(entry.message() for entry in replacement), request.messages[-1]]
        revised = replace(
            request, messages=revised_messages,
            context_projection_ref=sealed_context_projection_ref(purpose=request.operation, messages=revised_messages),
        )
        try:
            measured = self._client.measure_capacity(revised)
        except ModelCapacityRefused:
            logger.warning("Data-analysis review still exceeds capacity after history summary")
            return request
        if measured is None or measured.estimated_input_tokens >= capacity.estimated_input_tokens:
            logger.warning("Data-analysis history summary did not shrink the request")
            return request

        history[:] = replacement
        return revised

    def _pressure(self, request: StructuredModelRequest[_T]) -> ModelCapacityCheck | None:
        try:
            return self._client.measure_capacity(request)
        except ModelCapacityRefused as error:
            return error.check if error.reason_code == "context_capacity_exceeded" else None

    @staticmethod
    def _recent_boundary(history: Sequence[ReviewHistoryEntry], capacity: ModelCapacityCheck) -> int:
        retain = (capacity.context_window_tokens - capacity.output_reserve_tokens) * 16 // 100
        ascii_estimate = capacity.estimator_version == "ascii_json_bytes_v1"
        tokens = 0
        for index in range(len(history) - 1, -1, -1):
            size = len(json.dumps(history[index].message(), ensure_ascii=ascii_estimate).encode("utf-8"))
            tokens += size if ascii_estimate else (size + 3) // 4
            if tokens >= retain:
                return index
        return 0
