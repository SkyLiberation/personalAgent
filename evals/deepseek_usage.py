"""Fold provider usage from the root Session events supplied by the DeepSeek SDK."""
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict

from personal_agent.capabilities.contracts.model_usage import TokenCount


class HarnessTokenUsage(BaseModel):
    """Native TokenUsage has disjoint input, cache read and cache write buckets."""

    model_config = ConfigDict(frozen=True)
    inputTokens: TokenCount | None = None
    outputTokens: TokenCount | None = None
    cacheReadTokens: TokenCount | None = None
    cacheWriteTokens: TokenCount | None = None
    reasoningTokens: TokenCount | None = None
    totalTokens: TokenCount | None = None

    @property
    def input_buckets(self) -> tuple[int | None, ...]:
        return self.inputTokens, self.cacheReadTokens, self.cacheWriteTokens

    @property
    def component_sum(self) -> int:
        return sum(v for v in (*self.input_buckets, self.outputTokens) if v is not None)

    @property
    def exact_total(self) -> int | None:
        complete_buckets = None not in (*self.input_buckets, self.outputTokens)
        if self.totalTokens is None:
            return self.component_sum if complete_buckets else None
        if self.totalTokens < self.component_sum or (complete_buckets and self.totalTokens != self.component_sum):
            return None
        return self.totalTokens

    @property
    def known_tokens(self) -> int:
        total = self.exact_total
        return total if total is not None else self.component_sum

    @property
    def prompt_tokens(self) -> int | None:
        known = sum(v for v in self.input_buckets if v is not None)
        if (total := self.exact_total) is not None and self.outputTokens is not None:
            return total - self.outputTokens
        return known if None not in self.input_buckets else None


@dataclass(frozen=True)
class HarnessTurnUsage:
    main_attempts: tuple[HarnessTokenUsage | None, ...]
    summaries: tuple[HarnessTokenUsage | None, ...]
    unknown_usage_steps: int

    @property
    def samples(self) -> tuple[HarnessTokenUsage, ...]:
        return tuple(sample for sample in (*self.main_attempts, *self.summaries) if sample is not None)

    @property
    def known_tokens(self) -> int:
        return sum(sample.known_tokens for sample in self.samples)

    @property
    def unknown_usage_attempts(self) -> int:
        return len(self.main_attempts) + len(self.summaries) - sum(s.exact_total is not None for s in self.samples)

    @property
    def peak_input(self) -> int | None:
        return max((n for sample in self.samples if (n := sample.prompt_tokens) is not None), default=None)


def _settlement_usage(kind: str, data: dict) -> HarnessTokenUsage | None:
    usage = data.get("usage") if kind == "assistant/message" else None
    if usage is None:
        for record in reversed(data.get("stream", ())):
            if record.get("type") == "chunk" and record["chunk"].get("type") == "usage":
                usage = record["chunk"].get("usage")
                break
    return HarnessTokenUsage.model_validate(usage) if usage is not None else None


def read_harness_usage(events: Iterable[dict[str, Any]]) -> HarnessTurnUsage:
    """Keep the final sample of each step/retry slot and separate metered summaries."""
    steps: dict[tuple[int, int], list[HarnessTokenUsage | None]] = {}
    summaries: dict[str, HarnessTokenUsage | None] = {}
    for event in events:
        kind, data = event["type"], event["data"]
        if kind == "compaction/summary":
            usage = data.get("usage")
            if usage is not None or data.get("llmStreamCall") is True:
                summaries[data["compactionId"]] = HarnessTokenUsage.model_validate(usage) if usage is not None else None
            continue
        if kind not in ("step/start", "llm/retry-started", "assistant/attempt", "assistant/message"):
            continue
        slots = steps.setdefault((data["turn"], data["step"]), [None])
        if kind == "llm/retry-started":
            slots.append(None)
        elif kind.startswith("assistant/"):
            sample = _settlement_usage(kind, data)
            if sample is not None:
                slots[-1] = sample
    return HarnessTurnUsage(
        main_attempts=tuple(sample for slots in steps.values() for sample in slots),
        summaries=tuple(summaries.values()),
        unknown_usage_steps=sum(any(s is None or s.exact_total is None for s in slots) for slots in steps.values()),
    )
