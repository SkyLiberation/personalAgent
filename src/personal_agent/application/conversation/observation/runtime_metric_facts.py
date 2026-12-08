"""Authorized, immutable inputs to Turn metrics. Contains no prompt or tool result bodies."""

from collections import Counter
from dataclasses import dataclass
from functools import cached_property
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from personal_agent.capabilities.contracts.model import ModelAttemptRecord
from personal_agent.capabilities.contracts.model_failure import ModelRetryStop
from personal_agent.capabilities.contracts.model_usage import ModelUsageSample, ModelUsageSummary, summarize_model_usage
from personal_agent.kernel.contracts.scope import SessionId, TurnId
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.tool import ToolAuditSummary
from personal_agent.kernel.timing import ProcessInstant

from ..models import ModelResponseReference, ToolCallInterval, TurnContextComposition
from .step_tool_view import StepToolCall, StepToolView


class _Fact(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ModelRouteFact(_Fact):
    provider_host: str = Field(min_length=1)
    requested_model: str = Field(min_length=1)


class ModelAttemptFact(_Fact):
    lifecycle: ModelAttemptRecord
    reference: ModelResponseReference | None
    original_status: Literal["available", "missing", "corrupt", "unavailable", "not_received"]
    usage: ModelUsageSample
    request_route: ModelRouteFact | None = None

    @property
    def response_received(self) -> bool:
        return self.reference is not None or self.lifecycle.original_write_failed

    @property
    def transport_finished(self) -> bool:
        return self.response_received or self.lifecycle.failure is not None


class ContextCompositionChars(_Fact):
    """Disjoint lengths of the provider-neutral main request at assembly."""

    system: int = Field(ge=0)
    tools: int = Field(ge=0)
    messages: int = Field(ge=0)

    @classmethod
    def from_composition(cls, composition: TurnContextComposition) -> "ContextCompositionChars":
        return cls(
            system=composition.capability_projection_chars + composition.system_prompt_other_chars,
            tools=composition.model_action_definition_chars,
            messages=(composition.conversation_messages_chars + composition.typed_inputs_chars
                      + composition.native_history_chars),
        )


class ModelCallFact(_Fact):
    invocation_id: str
    step_no: int | None
    operation: str
    replaces_invocation_id: str | None = None
    replaced_by_invocation_id: str | None = None
    retry_stop_reason: ModelRetryStop | None = None
    status: Literal["pending", "decoded", "invalid", "failed"]
    attempts: tuple[ModelAttemptFact, ...]
    history_input_pressure_tokens: int | None = Field(ge=0)
    composition_chars: ContextCompositionChars | None = None
    consumed: bool
    step_started_at: ProcessInstant | None
    assistant_assembled_at: ProcessInstant | None
    step_closed_at: ProcessInstant | None
    previous_step_closed_at: ProcessInstant | None = None
    assembled_attempt_id: str | None

    @property
    def model_ms(self) -> float | None:
        return self.assistant_assembled_at.milliseconds_since(self.step_started_at) if self.assistant_assembled_at else None

    @property
    def step_ms(self) -> float | None:
        return self.step_closed_at.milliseconds_since(self.step_started_at) if self.step_closed_at else None

    @property
    def previous_step_gap_ms(self) -> float | None:
        start, previous_end = self.step_started_at, self.previous_step_closed_at
        if not start or not previous_end or start.clock_id != previous_end.clock_id:
            return None
        return max(0.0, (start.seconds - previous_end.seconds) * 1000)

    @property
    def first_token_at(self) -> ProcessInstant | None:
        if self.assembled_attempt_id is None:
            return None
        for item in self.attempts:
            attempt = item.lifecycle
            delta = attempt.first_delta_ms
            if attempt.caller_timed_out:
                if attempt.caller_deadline_ms is None:
                    return None
                # A detached worker can still receive tokens after the caller's deadline.
                if delta is not None and delta > attempt.caller_deadline_ms:
                    delta = None
            if delta is not None:
                origin = attempt.dispatched_at
                return origin.model_copy(update={"seconds": origin.seconds + delta / 1000}) if origin else None
            if attempt.attempt_id == self.assembled_attempt_id:
                break
        return None

    @property
    def first_token_ms(self) -> float | None:
        first = self.first_token_at
        return first.milliseconds_since(self.step_started_at) if first else None

    @property
    def decode_pair(self) -> tuple[float, int] | None:
        duration = self.assistant_assembled_at.milliseconds_since(self.first_token_at) if self.assistant_assembled_at else None
        if duration is None:
            return None
        output = self.assembled_usage.output_tokens
        return (duration, output) if output is not None else None

    @property
    def assembled_usage(self) -> ModelUsageSample:
        return next((a.usage for a in self.attempts if a.lifecycle.attempt_id == self.assembled_attempt_id),
                    ModelUsageSample())

    @property
    def last_attempt(self) -> ModelAttemptFact | None:
        return self.attempts[-1] if self.attempts else None


AuditStatus = Literal["available", "unauthorized", "unavailable"]


class AuditSampleMark(_Fact):
    collected_at: AwareDatetime
    rows_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


def audit_rows_digest(rows: tuple[ToolAuditSummary, ...]) -> str:
    return canonical_digest([row.model_dump(mode="json") for row in rows])


class TurnMetricsSnapshot(_Fact):
    """Facts fixed at one Journal revision and one scoped read of the gateway."""

    turn_id: TurnId
    session_id: SessionId
    turn_no: int = Field(ge=1)
    principal_id: str
    trace_revision: int = Field(ge=1)
    step_no: int | None = Field(ge=1)
    elapsed_ms: float | None = Field(ge=0, allow_inf_nan=False)
    model_calls: tuple[ModelCallFact, ...]
    tool_steps: tuple[StepToolView, ...]
    audit_status: AuditStatus
    audit_sample: AuditSampleMark | None = None
    audit_rows: tuple[ToolAuditSummary, ...]
    delegations: tuple[str, ...]

    @model_validator(mode="after")
    def validate_scope(self) -> "TurnMetricsSnapshot":
        ids = {call.invocation_id for call in self.model_calls}
        if len(ids) != len(self.model_calls):
            raise ValueError("repeated invocation in metrics snapshot")
        if self.step_no is not None and (len(self.model_calls) != 1 or self.model_calls[0].step_no != self.step_no):
            raise ValueError("metrics snapshot contains a different model step")
        seen: set[str] = set()
        for call in self.model_calls:
            for attempt in call.attempts:
                identity = attempt.lifecycle.attempt_id
                ref = attempt.reference
                if identity in seen or (ref and (ref.attempt_id != identity or ref.invocation_id != call.invocation_id)):
                    raise ValueError("model attempt has conflicting scope in metrics snapshot")
                seen.add(identity)
        if self.audit_status != "available" and self.audit_rows:
            raise ValueError("audit rows require an authorized source")
        if (self.audit_sample is not None) != (self.audit_status == "available"):
            raise ValueError("authorized audit rows require their explicit sample")
        if self.audit_sample is not None and self.audit_sample.rows_digest != audit_rows_digest(self.audit_rows):
            raise ValueError("audit rows do not match the sealed sample")
        if len({row.audit_id for row in self.audit_rows}) != len(self.audit_rows):
            raise ValueError("repeated tool audit row in metrics snapshot")
        if any((row.invocation_id not in ids if row.origin.kind == "model" else self.step_no is not None)
               for row in self.audit_rows):
            raise ValueError("audit row outside the captured Journal scope")
        steps = {(call.step_no, call.invocation_id) for call in self.model_calls if call.step_no is not None}
        if (len(steps) != len(self.tool_steps) or steps != {(s.step_no, s.invocation_id) for s in self.tool_steps}
                or any(s.turn_id != self.turn_id or s.trace_revision != self.trace_revision for s in self.tool_steps)):
            raise ValueError("tool evidence belongs to a different step or Journal revision")
        return self


@dataclass(frozen=True)
class ToolCallFact:
    name: str | None
    attempts: int | None
    source: Literal["tool", "control", "undeclared", "unknown", "runtime"]
    step: tuple[str, str, str, int] | None = None
    interval: ToolCallInterval | None = None
    result_failed: bool | None = None
    result_chars: int | None = None
    result_unpaired: bool | None = None

    @classmethod
    def from_step(cls, snapshot: TurnMetricsSnapshot, step: StepToolView, call: StepToolCall) -> "ToolCallFact":
        conversation = call.conversation
        failed = None
        if conversation.status in ("rejected_before_dispatch", "feedback"):
            failed = True
        elif conversation.status == "observed":
            if conversation.result_failed is not None:
                failed = conversation.result_failed
            elif conversation.observation_status in ("failed", "cancelled"):
                failed = True
            elif conversation.observation_status == "succeeded":
                failed = False
        return cls(call.model_tool_name, call.gateway.attempts, call.classification,
                   (snapshot.principal_id, snapshot.session_id, snapshot.turn_id, step.step_no),
                   call.interval, failed, call.next_request.result_chars,
                   conversation.status == "not_seen" and conversation.workspace_receipt_status is None
                   and call.next_request.status != "included")


@dataclass(frozen=True)
class ToolAttemptFact:
    name: str
    duration_ms: float | None
    finished: bool


@dataclass(frozen=True)
class RuntimeMetricInputs:
    """Only these scalar facts are exposed to metric definitions."""

    calls: tuple[ModelCallFact, ...]
    tools: tuple[ToolCallFact, ...]
    tool_attempts: tuple[ToolAttemptFact, ...]
    gateway_timeouts: tuple[tuple[str, bool | None], ...]
    audit_available: bool
    turn_durations: tuple[float | None, ...]
    missing_tool_lists: int = 0
    unread_audit_turns: int = 0
    latest_main_calls: tuple[ModelCallFact, ...] = ()
    closed_step_turns: tuple[bool, ...] = ()
    turn_main_spans: tuple[float | None, ...] = ()

    @cached_property
    def inter_step_gaps(self) -> tuple[float | None, ...]:
        return tuple(call.previous_step_gap_ms for call in self.steps if call.step_no > 1)

    @cached_property
    def steps(self) -> tuple[ModelCallFact, ...]:
        return tuple(call for call in self.calls if call.step_no is not None)

    @cached_property
    def assembled_steps(self) -> tuple[ModelCallFact, ...]:
        return tuple(step for step in self.steps if step.assembled_attempt_id is not None)

    @cached_property
    def decode_pairs(self) -> tuple[tuple[float, int], ...]:
        return tuple(pair for step in self.assembled_steps if (pair := step.decode_pair) is not None)

    @cached_property
    def native_tools(self) -> tuple[ToolCallFact, ...]:
        return tuple(call for call in self.tools if call.source in ("tool", "undeclared"))

    @cached_property
    def unclassified_tools(self) -> int:
        return sum(call.source == "unknown" for call in self.tools)

    @cached_property
    def registered(self) -> tuple[ModelAttemptFact, ...]:
        return tuple(attempt for call in self.calls for attempt in call.attempts)

    @cached_property
    def dispatched(self) -> tuple[ModelAttemptFact, ...]:
        return tuple(item for item in self.registered if item.lifecycle.dispatched)

    @cached_property
    def usage(self) -> ModelUsageSummary:
        return summarize_model_usage(item.usage for item in self.dispatched)

    @cached_property
    def step_usage(self) -> ModelUsageSummary:
        return summarize_model_usage(step.assembled_usage for step in self.assembled_steps)

    @cached_property
    def unknown_tool_calls(self) -> int:
        return sum(call.attempts is None for call in self.tools)

    @classmethod
    def from_snapshot(cls, snapshot: TurnMetricsSnapshot) -> "RuntimeMetricInputs":
        calls = tuple(call for step in snapshot.tool_steps for call in step.calls)
        logical = [ToolCallFact.from_step(snapshot, step, call) for step in snapshot.tool_steps for call in step.calls
                   if call.classification != "control"]
        # audit_ids contain only verified bindings. A composite call may have
        # confirmed subcalls even when its eventual total is still unknown.
        matched = {row_id for call in calls for row_id in call.gateway.audit_ids}
        physical: list[ToolAttemptFact] = []
        timeouts: list[tuple[str, bool | None]] = []
        by_id = {row.audit_id: row for row in snapshot.audit_rows}
        for call in calls:
            if call.gateway.attempts is not None or call.conversation.local_processing:
                continue
            # Missing rows affect the expected physical tools of an authorized
            # composite. Without audit permission only the model name is public.
            names = call.gateway.expected_names or ((call.model_tool_name,) if call.model_tool_name else ())
            expected = Counter(names)
            expected.subtract(by_id[i].tool_name for i in call.gateway.audit_ids if i in by_id)
            timeouts.extend((name, None) for name in expected.elements())
        for row in snapshot.audit_rows:
            # A scoped gateway row owns the caller outcome even when its model
            # declaration cannot be matched or its worker never left the queue.
            timeouts.append((row.tool_name, row.caller_timed_out))
            if row.origin.kind == "runtime":
                logical.append(ToolCallFact(row.tool_name, row.observed_attempt_count, "runtime"))
            elif row.audit_id not in matched:
                continue
            physical.extend(ToolAttemptFact(row.tool_name, attempt.duration_ms, attempt.exited_at is not None)
                            for attempt in row.physical_attempts)
        main = [call for call in snapshot.model_calls if call.step_no is not None and call.replaced_by_invocation_id is None]
        latest_main = main[-1] if main else None
        span = (latest_main.step_closed_at.milliseconds_since(main[0].step_started_at)
                if latest_main and latest_main.consumed and latest_main.step_closed_at else None)
        return cls(snapshot.model_calls, tuple(logical), tuple(physical), tuple(timeouts), snapshot.audit_status == "available",
                   (snapshot.elapsed_ms,) if snapshot.step_no is None else (),
                   missing_tool_lists=sum(step.call_list_status == "missing" for step in snapshot.tool_steps),
                   unread_audit_turns=int(snapshot.step_no is None and snapshot.audit_status != "available"),
                   latest_main_calls=(latest_main,) if latest_main is not None else (),
                   closed_step_turns=(any(c.consumed for c in main),),
                   turn_main_spans=(span,) if snapshot.step_no is None else ())
