"""Read a fixed Turn revision and project its already-authorized execution facts."""

from collections import defaultdict
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from functools import cache
from typing import Protocol

from pydantic import BaseModel, ConfigDict, ValidationError

from personal_agent.capabilities.contracts.model import ModelResponseRecord
from personal_agent.capabilities.contracts.model_usage import ModelUsageSample
from personal_agent.kernel.contracts.scope import SessionId, TurnId
from personal_agent.kernel.contracts.tool import ToolAuditSummary, ToolAuditUnavailable
from personal_agent.kernel.timing import ProcessInstant

from ..tool_observation import AGENT_ACTIVATION_TOOLS
from ..errors import ConversationOperationConflict, ConversationOperationNotFound, ConversationOriginalMissing
from .metric_definitions import MetricDefinition, MetricValue, RUNTIME_METRICS, fold_runtime_metrics
from ..model_history import decision_input_indices
from ..models import ActionObservation, InteractionTrace, ModelDecisionRecord, ModelResponseReference, StoredModelRequest, TurnContextComposition
from .runtime_metric_facts import (
    AuditSampleMark, AuditStatus, ContextCompositionChars, ModelAttemptFact, ModelCallFact, ModelRouteFact,
    RuntimeMetricInputs, TurnMetricsSnapshot, audit_rows_digest,
)
from .frozen_request import ModelRequestReader, RevisionReader
from .step_tool_view import StepAuditEvidence, build_step_tool_view


class TurnAuditReader(Protocol):
    def __call__(self, *, principal_id: str, session_id: str, turn_id: str,
                 invocation_ids: tuple[str, ...] | None) -> tuple[ToolAuditSummary, ...]: ...


ModelResponseReader = Callable[[str, ModelResponseReference], ModelResponseRecord]


class TurnMetricsView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    snapshot: TurnMetricsSnapshot
    metrics: tuple[MetricValue, ...]


class SessionMetricSource(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    turn_id: TurnId
    trace_revision: int
    audit_status: AuditStatus
    audit_sample: AuditSampleMark | None = None


class SessionMetricsView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    session_id: SessionId
    turns: tuple[SessionMetricSource, ...]
    metrics: tuple[MetricValue, ...]


def project_session_metrics(snapshots: tuple[TurnMetricsSnapshot, ...]) -> SessionMetricsView:
    if not snapshots:
        raise ConversationOperationNotFound("会话不存在")
    first = snapshots[0]
    if any(s.principal_id != first.principal_id or s.session_id != first.session_id for s in snapshots):
        raise ValueError("会话指标需要同一主体和会话的完整轮次")
    if sorted(s.turn_no for s in snapshots) != list(range(1, len(snapshots) + 1)):
        raise ValueError("会话快照必须从第一轮起连续且无重复")
    turns = tuple(SessionMetricSource(turn_id=s.turn_id, trace_revision=s.trace_revision, audit_status=s.audit_status,
                                     audit_sample=s.audit_sample)
                  for s in sorted(snapshots, key=lambda item: item.turn_no))
    return SessionMetricsView(session_id=first.session_id, turns=turns, metrics=project_dataset_metrics(snapshots))


def project_turn_metrics(snapshot: TurnMetricsSnapshot, definitions: tuple[MetricDefinition, ...] = RUNTIME_METRICS,
                         ) -> TurnMetricsView:
    return TurnMetricsView(snapshot=snapshot, metrics=fold_runtime_metrics(RuntimeMetricInputs.from_snapshot(snapshot),
                                                                          definitions))


def project_dataset_metrics(snapshots: Iterable[TurnMetricsSnapshot]) -> tuple[MetricValue, ...]:
    """Combine attempts before applying ratios. A Turn may enter the population only once."""
    groups: list[RuntimeMetricInputs] = []
    identities: set[tuple[str, str, str]] = set()
    positions: set[tuple[str, str, int]] = set()
    latest: dict[tuple[str, str], ModelCallFact] = {}
    for snapshot in sorted(snapshots, key=lambda s: (s.principal_id, s.session_id, s.turn_no)):
        session = (snapshot.principal_id, snapshot.session_id)
        identity = (snapshot.principal_id, snapshot.session_id, snapshot.turn_id)
        position = (*session, snapshot.turn_no)
        if snapshot.step_no is not None or identity in identities or position in positions:
            raise ValueError("dataset metrics require one whole snapshot per distinct Turn")
        identities.add(identity)
        positions.add(position)
        group = RuntimeMetricInputs.from_snapshot(snapshot)
        groups.append(group)
        if group.latest_main_calls:
            latest[session] = group.latest_main_calls[0]
    facts = RuntimeMetricInputs(
        calls=tuple(call for g in groups for call in g.calls),
        tools=tuple(tool for g in groups for tool in g.tools),
        tool_attempts=tuple(attempt for g in groups for attempt in g.tool_attempts),
        gateway_timeouts=tuple(outcome for g in groups for outcome in g.gateway_timeouts),
        audit_available=all(g.audit_available for g in groups),
        turn_durations=tuple(duration for g in groups for duration in g.turn_durations),
        missing_tool_lists=sum(g.missing_tool_lists for g in groups),
        unread_audit_turns=sum(g.unread_audit_turns for g in groups),
        latest_main_calls=tuple(latest.values()),
        closed_step_turns=tuple(closed for g in groups for closed in g.closed_step_turns),
        turn_main_spans=tuple(span for g in groups for span in g.turn_main_spans),
    )
    return fold_runtime_metrics(facts, RUNTIME_METRICS)


def _model_call(trace: InteractionTrace, call: ModelDecisionRecord, load: ModelResponseReader,
                composition: TurnContextComposition | None, previous_step_closed_at: ProcessInstant | None) -> ModelCallFact:
    references = {ref.attempt_id: ref for ref in call.response_refs}
    attempts = []
    for attempt in call.attempts:
        ref = references.get(attempt.attempt_id)
        sample = ModelUsageSample()
        capacity = attempt.capacity
        route = ModelRouteFact(provider_host=capacity.provider_host, requested_model=capacity.model) if capacity else None
        status = "missing" if attempt.original_write_failed else "not_received"
        if ref is not None:
            try:
                original = load(trace.turn_id, ref)
                sample = original.usage
                route = ModelRouteFact(provider_host=original.provider_host, requested_model=original.requested_model)
                status = "available"
            except (ConversationOriginalMissing, FileNotFoundError, KeyError):
                status = "missing"
            except (ConversationOperationConflict, ValidationError, UnicodeError, ValueError):
                status = "corrupt"
            except OSError:
                status = "unavailable"
        attempts.append(ModelAttemptFact(lifecycle=attempt, reference=ref, original_status=status, usage=sample,
                                         request_route=route))
    return ModelCallFact(invocation_id=call.invocation_id, step_no=call.step_no, operation=call.operation,
                         replaces_invocation_id=call.replaces_invocation_id,
                         replaced_by_invocation_id=call.replaced_by_invocation_id,
                         retry_stop_reason=call.retry_stop_reason,
                         status=call.status, attempts=tuple(attempts),
                         consumed=call.consumed, step_started_at=call.step_started_at,
                         assistant_assembled_at=call.assistant_assembled_at, step_closed_at=call.step_closed_at,
                         previous_step_closed_at=previous_step_closed_at,
                         assembled_attempt_id=(call.active_response_refs[-1].attempt_id
                                               if call.assistant is not None and call.active_response_refs else None),
                         history_input_pressure_tokens=composition.history_input_pressure_tokens if composition else None,
                         composition_chars=ContextCompositionChars.from_composition(composition) if composition else None)


def _delegations(trace: InteractionTrace, inputs: tuple[int, ...] | range) -> tuple[str, ...]:
    refs: dict[str, None] = {}
    for index in inputs:
        entry = trace.inputs[index]
        if (not isinstance(entry, ActionObservation) or entry.status != "succeeded"
                or entry.capability_id not in AGENT_ACTIVATION_TOOLS):
            continue
        data = entry.payload.get("data")
        if isinstance(data, dict) and isinstance(data.get("child_ref"), str):
            refs[data["child_ref"]] = None
    return tuple(refs)


def read_turn_metrics(trace: InteractionTrace, *, load_model_request: ModelRequestReader,
                      load_model_response: ModelResponseReader, load_audit: TurnAuditReader | None = None,
                      load_revision: RevisionReader | None = None, step_no: int | None = None,
                      sealed_audit: TurnMetricsSnapshot | None = None,
                      definitions: tuple[MetricDefinition, ...] = RUNTIME_METRICS) -> TurnMetricsView:
    snapshot = read_metrics_snapshot(trace, load_model_request=load_model_request, load_model_response=load_model_response,
                                     load_audit=load_audit, load_revision=load_revision, step_no=step_no,
                                     sealed_audit=sealed_audit)
    return project_turn_metrics(snapshot, definitions)


def read_metrics_snapshot(trace: InteractionTrace, *, load_model_request: ModelRequestReader,
                          load_model_response: ModelResponseReader, load_audit: TurnAuditReader | None = None,
                          load_revision: RevisionReader | None = None, step_no: int | None = None,
                          sealed_audit: TurnMetricsSnapshot | None = None) -> TurnMetricsSnapshot:
    """Authorization of the Turn precedes this call. None for audit grants no access."""
    calls = tuple(c for c in trace.model_decisions if step_no is None or c.step_no == step_no)
    if step_no is not None and not calls:
        raise ConversationOperationNotFound("conversation step not found")
    invocation_ids = tuple(call.invocation_id for call in calls)
    rows: tuple[ToolAuditSummary, ...] = ()
    audit_status: AuditStatus = "unauthorized"
    mark = None
    if sealed_audit is not None:
        scope = (trace.principal.principal_id, trace.session_id, trace.turn_id, trace.revision, step_no)
        if load_audit is not None or scope != (sealed_audit.principal_id, sealed_audit.session_id, sealed_audit.turn_id,
                                               sealed_audit.trace_revision, sealed_audit.step_no):
            raise ConversationOperationConflict("封存审计与所选轮次修订或步骤不一致")
        rows, audit_status, mark = sealed_audit.audit_rows, sealed_audit.audit_status, sealed_audit.audit_sample
    elif load_audit is not None:
        try:
            batch = load_audit(principal_id=trace.principal.principal_id, session_id=trace.session_id,
                               turn_id=trace.turn_id, invocation_ids=invocation_ids if step_no is not None else None)
            # A newer Journal step may have dispatched between our fixed revision and this read.
            visible = frozenset(invocation_ids)
            rows = tuple(sorted((row for row in batch if row.invocation_id in visible
                         or (row.origin.kind == "runtime" and step_no is None)), key=lambda row: row.audit_id))
            audit_status = "available"
            mark = AuditSampleMark(collected_at=datetime.now(UTC), rows_digest=audit_rows_digest(rows))
        except ToolAuditUnavailable:
            audit_status = "unavailable"

    by_invocation: dict[str, list[ToolAuditSummary]] = defaultdict(list)
    for row in rows:
        if row.origin.kind == "model":
            by_invocation[row.origin.invocation_id].append(row)

    # The current and following step often share the same sealed request.
    @cache
    def read_original(turn_id: str, invocation_id: str) -> StoredModelRequest | Exception:
        try:
            return load_model_request(turn_id, records[invocation_id])
        except (OSError, KeyError, ConversationOriginalMissing, ConversationOperationConflict, ValidationError, UnicodeError) as error:
            return error

    records = {record.invocation_id: record for record in trace.model_decisions}

    def request(turn_id: str, record: ModelDecisionRecord) -> StoredModelRequest:
        data = read_original(turn_id, record.invocation_id)
        if isinstance(data, Exception):
            raise data
        return data

    revision_reader = cache(load_revision) if load_revision is not None else None

    tools = tuple(build_step_tool_view(
        trace, call.step_no, load_model_request=request, load_revision=revision_reader,
        audit_evidence=StepAuditEvidence(status=audit_status, rows=tuple(by_invocation[call.invocation_id])),
    ) for call in calls if call.step_no is not None and call.replaced_by_invocation_id is None)
    compositions = {item.invocation_id: item for item in trace.context_composition}
    previous_ends = {c.step_no + 1: c.step_closed_at for c in trace.settled_steps}
    return TurnMetricsSnapshot(
        turn_id=trace.turn_id, session_id=trace.session_id, principal_id=trace.principal.principal_id,
        # The Journal timeline carries the first input and one reply/input pair per successor.
        turn_no=(len(trace.messages) + 1) // 2, trace_revision=trace.revision, step_no=step_no,
        elapsed_ms=trace.timing.elapsed_ms if trace.timing and step_no is None else None,
        model_calls=tuple(_model_call(trace, c, load_model_response, compositions.get(c.invocation_id),
                                     previous_ends.get(c.step_no)) for c in calls),
        tool_steps=tools, audit_status=audit_status, audit_sample=mark, audit_rows=rows,
        delegations=_delegations(trace, range(len(trace.inputs)) if step_no is None
                                 else tuple(decision_input_indices(trace, calls[0]))),
    )
