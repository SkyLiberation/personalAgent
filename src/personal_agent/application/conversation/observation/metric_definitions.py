"""Pure projections over authorized runtime facts, shared by every consumer."""

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
import logging
from statistics import mean
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .runtime_metric_facts import ModelAttemptFact, RuntimeMetricInputs, ToolCallFact


MetricUnit = Literal["count", "tokens", "ratio", "ms", "tokens/s", "chars"]
_LOGGER = logging.getLogger(__name__)


class MetricValue(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    key: str
    label: str
    unit: MetricUnit
    value: int | float | None
    observed: int = Field(ge=0)
    eligible: int = Field(ge=0)
    status: Literal["ok", "partial", "unknown", "unavailable"]
    dimension: str | None = None
    uncovered_calls: int = Field(default=0, ge=0)
    uncovered_sources: int = Field(default=0, ge=0)


@dataclass(frozen=True, slots=True)
class Reading:
    value: float | int | None
    observed: int
    eligible: int
    dimension: str | None = None
    uncovered_calls: int = 0
    uncovered_sources: int = 0


@dataclass(frozen=True, slots=True)
class MetricDefinition:
    key: str
    label: str
    unit: MetricUnit
    measure: Callable[[RuntimeMetricInputs], Reading | Iterable[Reading]]


def _count(n: int, population: int | None = None) -> Reading:
    inspected = n if population is None else population
    return Reading(n, inspected, inspected)


def _measured(values: Iterable[int | float | None], aggregate: Callable, eligible: int) -> Reading:
    samples = [value for value in values if value is not None]
    return Reading(aggregate(samples) if samples else None, len(samples), eligible)


def _ttft(facts: RuntimeMetricInputs) -> Reading:
    return _measured((a.lifecycle.first_delta_ms for a in facts.dispatched),
                     lambda samples: sum(samples) / len(samples), len(facts.dispatched))


def _window_pressure(facts: RuntimeMetricInputs) -> Reading:
    ratios = ((c.estimated_input_tokens + c.output_reserve_tokens + c.protocol_reserve_tokens) / c.context_window_tokens
              for attempt in facts.dispatched if (c := attempt.lifecycle.capacity) is not None)
    return _measured(ratios, max, len(facts.dispatched))


def _transport_failures(facts: RuntimeMetricInputs) -> Reading:
    settled = [a for a in facts.dispatched if a.transport_finished]
    errors = sum(a.lifecycle.transport_error is not None for a in settled)
    return Reading(errors if settled or not facts.dispatched else None, len(settled), len(facts.dispatched))


def _decode_failures(facts: RuntimeMetricInputs) -> Reading:
    accepted = [a for a in facts.dispatched if a.reference is not None and not a.lifecycle.caller_timed_out]
    decoded = [a for a in accepted if a.lifecycle.decode_status in ("decoded", "invalid", "error")]
    errors = sum(a.lifecycle.decode_status != "decoded" for a in decoded)
    return Reading(errors if decoded or not accepted else None, len(decoded), len(accepted))


def _generation_rate(facts: RuntimeMetricInputs) -> Reading:
    tokens = 0
    milliseconds = 0.0
    seen = 0
    for attempt in facts.dispatched:
        first, last = attempt.lifecycle.first_delta_ms, attempt.lifecycle.last_delta_ms
        if first is None or last is None or last <= first or attempt.usage.output_tokens is None:
            continue
        milliseconds += last - first
        tokens += attempt.usage.output_tokens
        seen += 1
    return Reading(tokens * 1000 / milliseconds if milliseconds else None, seen, len(facts.dispatched))


def _step_sum(values: Iterable[float | None]) -> Reading:
    samples = tuple(values)
    return _measured(samples, sum, len(samples)) if samples else Reading(0, 0, 0)


def _step_ttft(facts: RuntimeMetricInputs, *, mean: bool = False) -> Reading:
    total = _step_sum(step.first_token_ms for step in facts.assembled_steps)
    if mean:
        return Reading(total.value / total.observed if total.observed else None, total.observed, total.eligible)
    return total


def _step_decode(facts: RuntimeMetricInputs, *, field: Literal["ms", "tokens", "rate"]) -> Reading:
    pairs = facts.decode_pairs
    duration = sum(ms for ms, _ in pairs)
    tokens = sum(output for _, output in pairs)
    eligible = len(facts.assembled_steps)
    if field == "rate":
        value = tokens * 1000 / duration if duration > 0 else None
    elif not pairs and eligible:
        value = None
    else:
        value = duration if field == "ms" else tokens
    return Reading(value, len(pairs), eligible)


def _transport_retries(facts: RuntimeMetricInputs) -> Reading:
    flags = tuple(a.lifecycle.transport_retry for a in facts.dispatched)
    return _step_sum(flags)


def _tool_executions(facts: RuntimeMetricInputs) -> Reading:
    counts = [tool.attempts for tool in facts.tools if tool.attempts is not None]
    value = len(facts.tool_attempts) if facts.tool_attempts or counts or (facts.audit_available and not facts.tools) else None
    sources = facts.missing_tool_lists + facts.unread_audit_turns
    if not counts and not facts.tool_attempts and sources:
        value = None
    return Reading(value, len(counts), len(facts.tools), uncovered_sources=sources)


def _unknown_tool_attempts(facts: RuntimeMetricInputs) -> Reading:
    count = len(facts.tools)
    missing = facts.missing_tool_lists + facts.unread_audit_turns
    return Reading(facts.unknown_tool_calls if count or not missing else None, count, count, uncovered_sources=missing)


def _tool_exits(facts: RuntimeMetricInputs, *, duration: bool) -> Reading:
    elapsed = [attempt.duration_ms for attempt in facts.tool_attempts if attempt.duration_ms is not None]
    count = len(facts.tool_attempts)
    if duration:
        value = sum(elapsed) if elapsed or not count else None
    else:
        value = sum(attempt.finished for attempt in facts.tool_attempts)
    if not count and (not facts.audit_available or facts.unknown_tool_calls or facts.missing_tool_lists):
        value = None
    return Reading(value, len(elapsed), count, uncovered_calls=facts.unknown_tool_calls,
                   uncovered_sources=facts.missing_tool_lists + facts.unread_audit_turns)


def _native_reading(facts: RuntimeMetricInputs, value: int | float | None, observed: int) -> Reading:
    tools = len(facts.native_tools)
    uncovered = facts.unclassified_tools + facts.missing_tool_lists
    if not observed and (tools or uncovered):
        value = None
    return Reading(value, observed, tools, uncovered_calls=facts.unclassified_tools,
                   uncovered_sources=facts.missing_tool_lists)


def _tool_subtotal(facts: RuntimeMetricInputs, measure: Callable[[ToolCallFact], int | float | None]) -> Reading:
    values = [v for call in facts.native_tools if (v := measure(call)) is not None]
    return _native_reading(facts, sum(values), len(values))


def _tool_time(facts: RuntimeMetricInputs, *, wall: bool) -> Reading:
    groups = defaultdict(list)
    seen = 0
    elapsed = 0.0
    for call in facts.native_tools:
        span = call.interval
        if span is None or span.settled_at is None:
            continue
        end = max(span.settled_at, span.started_at)
        if wall:
            groups[call.step].append((span.started_at, end))
        else:
            elapsed += (end - span.started_at).total_seconds() * 1000
        seen += 1
    for intervals in groups.values():
        covered_until = None
        for start, end in sorted(intervals):
            start = start if covered_until is None else max(start, covered_until)
            if start <= end:
                elapsed += (end - start).total_seconds() * 1000
                covered_until = end
    return _native_reading(facts, elapsed, seen)


def _tool_counts(facts: RuntimeMetricInputs) -> Iterable[Reading]:
    counts = Counter(call.name for call in facts.native_tools if call.name is not None)
    missing = facts.unclassified_tools + sum(call.name is None for call in facts.native_tools)
    if (missing or facts.missing_tool_lists) and not counts:
        yield Reading(None, 0, 0, uncovered_calls=missing, uncovered_sources=facts.missing_tool_lists)
    for name, count in counts.most_common():
        yield Reading(count, count, count, name, uncovered_calls=missing, uncovered_sources=facts.missing_tool_lists)


def _tool_timeouts(facts: RuntimeMetricInputs) -> Iterable[Reading]:
    groups = Counter(name for name, _ in facts.gateway_timeouts)
    observed = Counter(name for name, timeout in facts.gateway_timeouts if timeout is not None)
    timeouts = Counter(name for name, timeout in facts.gateway_timeouts if timeout)
    missing_sources = facts.missing_tool_lists + facts.unread_audit_turns
    if not groups and (not facts.audit_available or facts.missing_tool_lists):
        yield Reading(None, 0, 0, uncovered_sources=missing_sources)
    for name in sorted(groups):
        yield Reading(timeouts[name] if observed[name] else None, observed[name], groups[name], name,
                      uncovered_sources=missing_sources)


def _usage_subtotal(field: str, *, assembled: bool = False) -> Callable[[RuntimeMetricInputs], Reading]:
    def measure(facts: RuntimeMetricInputs) -> Reading:
        summary = facts.step_usage if assembled else facts.usage
        eligible = summary.attempts if assembled else len(facts.registered)
        subtotal = getattr(summary, field)
        return Reading(subtotal.tokens if eligible else 0, subtotal.observed_attempts, eligible)
    return measure


def _known_tokens(attempts: tuple[ModelAttemptFact, ...] | list[ModelAttemptFact], dimension: str | None = None) -> Reading:
    if not attempts:
        return _count(0)
    samples = [a.usage for a in attempts if a.lifecycle.dispatched and any(v is not None for v in
               (a.usage.total_tokens, a.usage.input_tokens, a.usage.output_tokens))]
    return Reading(sum(s.known_tokens for s in samples) if samples else None, len(samples), len(attempts), dimension)


def _route_usage(facts: RuntimeMetricInputs) -> Iterable[Reading]:
    groups = defaultdict(list)
    for attempt in facts.registered:
        route = attempt.request_route
        label = f"{route.provider_host}/{route.requested_model}" if route else "路由未知"
        groups[label].append(attempt)
    for label, attempts in sorted(groups.items()):
        yield _known_tokens(attempts, label)


def _last_context_size(measure: Callable[[ModelAttemptFact], int | None]) -> Callable[[RuntimeMetricInputs], Reading]:
    def project(facts: RuntimeMetricInputs) -> Reading:
        values = (measure(attempt) for call in facts.latest_main_calls if (attempt := call.last_attempt))
        return _measured(values, mean, len(facts.latest_main_calls))
    return project


def _last_input_window_ratio(facts: RuntimeMetricInputs) -> Reading:
    inputs = windows = observed = 0
    for call in facts.latest_main_calls:
        attempt = call.last_attempt
        if attempt is None or attempt.usage.input_tokens is None or attempt.lifecycle.capacity is None:
            continue
        inputs += attempt.usage.input_tokens
        windows += attempt.lifecycle.capacity.context_window_tokens
        observed += 1
    return Reading(inputs / windows if windows else None, observed, len(facts.latest_main_calls))


def _last_composition(facts: RuntimeMetricInputs) -> Iterable[Reading]:
    observed = [c.composition_chars for c in facts.latest_main_calls if c.composition_chars is not None]
    for dimension in ("system", "tools", "messages"):
        value = mean(getattr(sample, dimension) for sample in observed) if observed else None
        yield Reading(value, len(observed), len(facts.latest_main_calls), dimension)


RUNTIME_METRICS = (
    MetricDefinition("model.calls", "逻辑模型调用", "count", lambda f: _count(len(f.calls))),
    MetricDefinition("model.attempts", "已确认派发的模型尝试", "count",
                     lambda f: Reading(len(f.dispatched), len(f.dispatched), len(f.registered))),
    MetricDefinition("model.dispatch_unknown", "已登记但派发未知", "count",
                     lambda f: _count(len(f.registered) - len(f.dispatched), len(f.registered))),
    MetricDefinition("model.terminal_attempts", "已结束的传输尝试", "count", lambda f: _count(sum(
        a.transport_finished for a in f.dispatched), len(f.dispatched))),
    MetricDefinition("model.received", "已收到完整响应", "count",
                     lambda f: _count(sum(a.response_received for a in f.dispatched), len(f.dispatched))),
    MetricDefinition("model.transport_errors", "传输失败", "count", _transport_failures),
    MetricDefinition("model.decode_errors", "解码失败", "count", _decode_failures),
    MetricDefinition("model.caller_timeouts", "调用方超时", "count",
                     lambda f: _count(sum(a.lifecycle.caller_timed_out for a in f.registered), len(f.registered))),
    *(MetricDefinition(f"model.{key}", label, "tokens", _usage_subtotal(key)) for key, label in (
        ("input_tokens", "已知输入 token"), ("output_tokens", "已知输出 token"),
        ("cache_read_tokens", "已知缓存读取"), ("cache_write_tokens", "已知缓存写入"),
        ("cache_miss_input_tokens", "已知未命中输入（含写入）"), ("uncached_input_tokens", "已知未读写缓存的输入"),
        ("reasoning_tokens", "已知推理 token"),
    )),
    MetricDefinition("model.total_tokens", "完整 token 总量", "tokens", lambda f: Reading(
        f.usage.total_tokens.complete(len(f.registered)) if f.registered else 0,
        f.usage.total_tokens.observed_attempts, len(f.registered))),
    MetricDefinition("model.known_tokens", "已知 token 小计", "tokens", lambda f: _known_tokens(f.registered)),
    MetricDefinition("model.known_tokens_by_route", "按请求路由统计已知 token", "tokens", _route_usage),
    MetricDefinition("model.unknown_usage", "已派发且用量不完整的尝试", "count",
                     lambda f: _count(f.usage.unknown_total_attempts, len(f.dispatched))),
    MetricDefinition("model.cache_hit_rate", "输入缓存命中率", "ratio", lambda f: Reading(
        f.usage.cache_hit_rate, f.usage.cache_hit_attempts, len(f.registered))),
    MetricDefinition("step.input_tokens", "已组装主步骤消息的累计输入", "tokens", _usage_subtotal("input_tokens", assembled=True)),
    MetricDefinition("step.output_tokens", "已组装主步骤消息的累计输出", "tokens", _usage_subtotal("output_tokens", assembled=True)),
    MetricDefinition("step.cache_hit_rate", "已组装主步骤消息的输入缓存命中率", "ratio", lambda f: Reading(
        f.step_usage.cache_hit_rate, f.step_usage.cache_hit_attempts, f.step_usage.attempts)),
    MetricDefinition("model.transport_retries", "已派发的模型传输重试", "count", _transport_retries),
    MetricDefinition("model.ttft_ms", "物理尝试平均首 token 等待", "ms", _ttft),
    MetricDefinition("model.output_rate", "物理尝试首末增量间输出速度", "tokens/s", _generation_rate),
    MetricDefinition("model.elapsed_ms", "模型尝试累计耗时", "ms", lambda f: _measured(
        (a.lifecycle.elapsed_ms for a in f.dispatched), sum, len(f.dispatched))),
    MetricDefinition("turn.closed_step_turns", "已有闭合主步骤的轮数", "count",
                     lambda f: _count(sum(f.closed_step_turns), len(f.closed_step_turns))),
    MetricDefinition("step.closed", "已闭合主步骤", "count", lambda f: _count(sum(s.consumed for s in f.steps), len(f.steps))),
    MetricDefinition("step.wall_ms", "已闭合主步骤累计经过时间", "ms",
                     lambda f: _step_sum(s.step_ms for s in f.steps if s.consumed)),
    MetricDefinition("turn.main_span_ms", "各轮首个主步骤开始至末个主步骤闭合", "ms",
                     lambda f: _measured(f.turn_main_spans, sum, len(f.turn_main_spans))),
    MetricDefinition("step.inter_step_idle_ms", "同轮相邻主步骤之间的空档合计", "ms",
                     lambda f: _measured(f.inter_step_gaps, sum, len(f.inter_step_gaps))),
    MetricDefinition("step.llm_ms", "主步骤开始至消息组装累计耗时", "ms",
                     lambda f: _step_sum(s.model_ms for s in f.assembled_steps)),
    MetricDefinition("step.ttft_ms", "主步骤首 token 等待合计", "ms", _step_ttft),
    MetricDefinition("step.ttft_steps", "有首 token 计时的主步骤", "count", lambda f: _count(
        sum(s.first_token_ms is not None for s in f.assembled_steps), len(f.assembled_steps))),
    MetricDefinition("step.mean_ttft_ms", "主步骤平均首 token 等待", "ms", lambda f: _step_ttft(f, mean=True)),
    MetricDefinition("step.decode_ms", "首 token 至组装消息的配对耗时", "ms", lambda f: _step_decode(f, field="ms")),
    MetricDefinition("step.decode_tokens", "配对主步骤的输出 token", "tokens", lambda f: _step_decode(f, field="tokens")),
    MetricDefinition("step.output_rate", "主步骤配对输出速度", "tokens/s", lambda f: _step_decode(f, field="rate")),
    MetricDefinition("model.window_pressure", "发送前含预留的最高预算占比", "ratio", _window_pressure),
    MetricDefinition("context.last_input_tokens", "各会话末主步骤平均实测输入", "tokens",
                     _last_context_size(lambda a: a.usage.input_tokens)),
    MetricDefinition("context.estimated_input_tokens", "各会话末主步骤发送前平均估算输入", "tokens",
                     _last_context_size(lambda a: a.lifecycle.capacity.estimated_input_tokens if a.lifecycle.capacity else None)),
    MetricDefinition("context.window_tokens", "各会话末主步骤平均上下文窗口", "tokens",
                     _last_context_size(lambda a: a.lifecycle.capacity.context_window_tokens if a.lifecycle.capacity else None)),
    MetricDefinition("context.input_window_ratio", "末主步骤实测输入占窗口比例（按窗口加权）", "ratio", _last_input_window_ratio),
    MetricDefinition("context.composition_chars", "各会话末主步骤平均输入组成", "chars", _last_composition),
    MetricDefinition("model.history_pressure", "主步骤最高历史压缩输入压力", "tokens", lambda f: _measured(
        (c.history_input_pressure_tokens for c in f.calls if c.step_no is not None), max,
        sum(c.step_no is not None for c in f.calls))),
    MetricDefinition("tool.calls", "模型发起的工具调用", "count",
                     lambda f: _native_reading(f, len(f.native_tools), len(f.native_tools))),
    MetricDefinition("tool.calls_by_name", "按名称统计模型工具调用", "count", _tool_counts),
    MetricDefinition("tool.errors", "返回错误的模型工具调用", "count", lambda f: _tool_subtotal(f, lambda c: c.result_failed)),
    MetricDefinition("tool.unpaired_calls", "缺少可配对结果的模型工具调用", "count",
                     lambda f: _tool_subtotal(f, lambda c: c.result_unpaired)),
    MetricDefinition("tool.output_chars", "下一主步骤收到的工具结果字符", "chars",
                     lambda f: _tool_subtotal(f, lambda c: c.result_chars)),
    MetricDefinition("tool.elapsed_ms", "模型工具调用累计等待", "ms", lambda f: _tool_time(f, wall=False)),
    MetricDefinition("tool.wall_ms", "各步骤工具调用并集耗时", "ms", lambda f: _tool_time(f, wall=True)),
    MetricDefinition("tool.attempts", "工具执行次数", "count", _tool_executions),
    MetricDefinition("tool.completed_attempts", "已退出的工具执行", "count", lambda f: _tool_exits(f, duration=False)),
    MetricDefinition("tool.unknown_call_attempts", "执行次数未知的工具调用", "count", _unknown_tool_attempts),
    MetricDefinition("tool.executor_elapsed_ms", "工具执行器累计耗时", "ms", lambda f: _tool_exits(f, duration=True)),
    MetricDefinition("tool.timeouts_by_name", "工具调用方超时", "count", _tool_timeouts),
    MetricDefinition("turn.elapsed_ms", "各轮经过时间合计", "ms",
                     lambda f: _measured(f.turn_durations, sum, len(f.turn_durations))),
)


def fold_runtime_metrics(facts: RuntimeMetricInputs, definitions: tuple[MetricDefinition, ...]) -> tuple[MetricValue, ...]:
    values: list[MetricValue] = []
    for definition in definitions:
        try:
            result = definition.measure(facts)
            rows = (result,) if isinstance(result, Reading) else tuple(result)
            measured = tuple(MetricValue(
                key=definition.key, label=definition.label, unit=definition.unit, value=row.value,
                observed=row.observed, eligible=row.eligible, dimension=row.dimension, uncovered_calls=row.uncovered_calls,
                uncovered_sources=row.uncovered_sources,
                status=("unknown" if row.value is None else "partial"
                        if row.observed < row.eligible or row.uncovered_calls or row.uncovered_sources else "ok"),
            ) for row in rows)
        except Exception as error:
            # A failed extension cannot invalidate the other projections or alter execution.
            _LOGGER.warning("metric %s unavailable (%s)", definition.key, type(error).__name__)
            measured = (MetricValue(key=definition.key, label=definition.label, unit=definition.unit,
                                    value=None, observed=0, eligible=0, status="unavailable"),)
        values.extend(measured)
    return tuple(values)
