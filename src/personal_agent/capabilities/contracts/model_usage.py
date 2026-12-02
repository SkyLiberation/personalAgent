"""Token usage reported by OpenAI-compatible providers and its read projections."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator


TokenCount = Annotated[int, Field(strict=True, ge=0)]


def _field(value: object, name: str) -> object:
    if isinstance(value, Mapping):
        return value.get(name)
    return getattr(value, name, None)


def _count(*values: object) -> int | None:
    return next((v for v in values if type(v) is int and v >= 0), None)


class ModelUsageSample(BaseModel):
    """Input includes cache hits/writes. Output includes reasoning tokens."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input_tokens: TokenCount | None = None
    cache_read_tokens: TokenCount | None = None
    cache_write_tokens: TokenCount | None = None
    cache_miss_input_tokens: TokenCount | None = None
    output_tokens: TokenCount | None = None
    reasoning_tokens: TokenCount | None = None
    total_tokens: TokenCount | None = None

    @model_validator(mode="before")
    @classmethod
    def _complete_cache_buckets(cls, data: object) -> object:
        if not isinstance(data, Mapping):
            return data
        inputs, reads, misses = (_count(data.get(key)) for key in
                                 ("input_tokens", "cache_read_tokens", "cache_miss_input_tokens"))
        if inputs is None:
            return data
        if reads is not None and misses is None and reads <= inputs:
            return {**data, "cache_miss_input_tokens": inputs - reads}
        if misses is not None and reads is None and misses <= inputs:
            return {**data, "cache_read_tokens": inputs - misses}
        return data

    @classmethod
    def from_provider(cls, usage: object) -> ModelUsageSample:
        """Read either the SDK usage object or the unmodified provider JSON."""
        inputs = _count(_field(usage, "input_tokens"), _field(usage, "prompt_tokens"))
        outputs = _count(_field(usage, "output_tokens"), _field(usage, "completion_tokens"))
        total = _count(_field(usage, "total_tokens"))
        if total is None and inputs is not None and outputs is not None:
            total = inputs + outputs
        prompt_details = _field(usage, "prompt_tokens_details")
        input_details = _field(usage, "input_tokens_details")
        cache_read = _count(
            _field(prompt_details, "cached_tokens"), _field(input_details, "cached_tokens"),
            _field(usage, "prompt_cache_hit_tokens"), _field(usage, "cached_tokens"),
        )
        cache_write = _count(_field(prompt_details, "cache_write_tokens"), _field(input_details, "cache_write_tokens"))
        cache_miss = _count(_field(usage, "prompt_cache_miss_tokens"))
        if inputs is not None and (
            (cache_read is not None and cache_read > inputs)
            or (cache_miss is not None and cache_miss > inputs)
            or (cache_read is not None and cache_miss is not None and cache_read + cache_miss != inputs)
        ):
            cache_read = cache_miss = None
        reasoning = _count(_field(_field(usage, "completion_tokens_details"), "reasoning_tokens"),
                           _field(_field(usage, "output_tokens_details"), "reasoning_tokens"))
        if reasoning is not None and outputs is not None and reasoning > outputs:
            reasoning = None
        misses = inputs - cache_read if inputs is not None and cache_read is not None else cache_miss
        if cache_write is not None and ((inputs is not None and cache_write > inputs)
                                        or (misses is not None and cache_write > misses)):
            cache_write = None
        return cls(input_tokens=inputs, output_tokens=outputs, total_tokens=total,
                   cache_read_tokens=cache_read, cache_write_tokens=cache_write,
                   cache_miss_input_tokens=cache_miss, reasoning_tokens=reasoning)

    @property
    def known_tokens(self) -> int:
        """Lower bound used by budgets when only some components are known."""
        if self.total_tokens is not None:
            return self.total_tokens
        return (self.input_tokens or 0) + (self.output_tokens or 0)

    @property
    def uncached_input_tokens(self) -> int | None:
        """Fresh input excludes both cache reads and separately counted writes."""
        misses, writes = self.cache_miss_input_tokens, self.cache_write_tokens
        if misses == 0 and writes in (None, 0):
            return 0
        return misses - writes if misses is not None and writes is not None and writes <= misses else None


class TokenSubtotal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tokens: TokenCount | None
    observed_attempts: TokenCount

    @classmethod
    def from_samples(cls, values: Iterable[int | None]) -> TokenSubtotal:
        reported = [value for value in values if value is not None]
        return cls(tokens=sum(reported) if reported else None, observed_attempts=len(reported))

    def complete(self, attempts: int) -> int | None:
        return self.tokens if self.observed_attempts == attempts else None


class ModelUsageSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    attempts: TokenCount
    input_tokens: TokenSubtotal
    cache_read_tokens: TokenSubtotal
    cache_write_tokens: TokenSubtotal
    cache_miss_input_tokens: TokenSubtotal
    uncached_input_tokens: TokenSubtotal
    output_tokens: TokenSubtotal
    reasoning_tokens: TokenSubtotal
    total_tokens: TokenSubtotal
    known_tokens: TokenCount
    cache_hit_inputs: TokenCount
    cache_hit_reads: TokenCount
    cache_hit_attempts: TokenCount

    @property
    def cache_hit_rate(self) -> float | None:
        return self.cache_hit_reads / self.cache_hit_inputs if self.cache_hit_inputs else None

    @property
    def unknown_total_attempts(self) -> int:
        return self.attempts - self.total_tokens.observed_attempts


def summarize_model_usage(samples: Iterable[ModelUsageSample]) -> ModelUsageSummary:
    batch = tuple(samples)
    cache_inputs = cache_reads = cache_attempts = 0
    for usage in batch:
        inputs, reads = usage.input_tokens, usage.cache_read_tokens
        if inputs is not None and reads is not None and reads <= inputs:
            cache_inputs += inputs
            cache_reads += reads
            cache_attempts += 1
    return ModelUsageSummary(
        attempts=len(batch), known_tokens=sum(usage.known_tokens for usage in batch),
        uncached_input_tokens=TokenSubtotal.from_samples(usage.uncached_input_tokens for usage in batch),
        **{name: TokenSubtotal.from_samples(getattr(usage, name) for usage in batch)
           for name in ModelUsageSample.model_fields},
        cache_hit_inputs=cache_inputs, cache_hit_reads=cache_reads, cache_hit_attempts=cache_attempts,
    )
