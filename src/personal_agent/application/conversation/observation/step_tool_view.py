"""Read one step's tool calls from authorized, committed evidence."""

from collections import Counter
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from personal_agent.capabilities.contracts.model import ModelActionDefinition
from personal_agent.kernel.contracts.scope import TurnId
from personal_agent.kernel.contracts.tool import ToolAuditSummary, ToolBindingIdentity
from personal_agent.kernel.llm_schemas import model_tool_wire_name
from personal_agent.kernel.mcp_names import mcp_tool_name

from ..errors import ConversationOperationConflict, ConversationOperationNotFound, ConversationOriginalMissing
from ..history_models import HistoryNode
from ..model_history import decision_input_indices
from ..models import (
    ActionObservation,
    DecisionFeedback,
    InteractionTrace,
    ModelDecisionRecord,
    StoredModelRequest,
    ToolCallInterval,
)
from ..todo import TodoItemRef
from .frozen_request import (
    BoundRequestPart, FrozenRequestHistory, ModelRequestReader, RequestEvidence, RevisionReader, bind_request_history, read_request,
)
from ..workspace_changes import ReceiptStatus, WorkspaceChangeOperation


@dataclass(frozen=True, slots=True)
class StepAuditEvidence:
    """One authorized, scope-filtered sample, read before projecting this step."""
    status: Literal["unauthorized", "unavailable", "available"]
    rows: tuple[ToolAuditSummary, ...] = ()


CallClassification = Literal["tool", "control", "undeclared", "unknown"]


class _View(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StepToolGateway(_View):
    status: Literal[
        "unauthorized", "unavailable", "not_found", "local_handled", "recorded", "binding_unverified", "ambiguous",
    ]
    attempts: int | None = None
    known_attempts: int | None = None
    unsettled: bool = False
    audit_ids: tuple[int, ...] = ()
    expected_names: tuple[str, ...] = ()


class StepToolConversation(_View):
    status: Literal["observed", "rejected_before_dispatch", "feedback", "not_seen"]
    observation_status: Literal["succeeded", "failed", "running", "cancelled", "unknown"] | None = None
    result_failed: bool | None = None
    reason_code: str | None = None
    rejection_phase: Literal["before_dispatch", "after_result"] | None = None
    rejection_scope: Literal["call", "batch"] | None = None
    result_validation_failed: bool = False
    local_processing: bool = False
    workspace_receipt_status: ReceiptStatus | None = None
    todo_item: TodoItemRef | None = None


class StepToolNextRequest(_View):
    status: Literal["included", "feedback", "summary_reference", "not_included", "no_next_step", "insufficient_evidence", "conflict"]
    step_no: int | None = None
    request_evidence: RequestEvidence | None = None
    result_chars: int | None = Field(default=None, ge=0)
    variant: Literal["original", "shortened"] | None = None
    position: tuple[Literal["messages", "model_history"], int, str | None] | None = None
    source_node_id: str | None = None


class StepToolCall(_View):
    model_tool_name: str | None
    call_id: str
    classification: CallClassification
    gateway: StepToolGateway
    conversation: StepToolConversation
    next_request: StepToolNextRequest
    interval: ToolCallInterval | None = None

    @model_validator(mode="after")
    def validate_interval(self) -> "StepToolCall":
        if self.interval is not None and self.interval.call_id != self.call_id:
            raise ValueError("tool interval belongs to a different call")
        return self


class StepToolView(_View):
    turn_id: TurnId
    step_no: int
    invocation_id: str
    trace_revision: int
    step_status: Literal["pending", "decoded", "invalid", "failed"]
    call_list_status: Literal["available", "missing"]
    declaration_evidence: RequestEvidence | None = None
    calls: tuple[StepToolCall, ...] = ()


@dataclass(frozen=True, slots=True)
class _NativeCall:
    call_id: str
    name: str | None
    classification: CallClassification
    definition: ModelActionDefinition | None


def _native_calls(record: ModelDecisionRecord, request: StoredModelRequest | None) -> tuple[_NativeCall, ...]:
    if record.assistant is None:
        return ()
    definitions = {item.name: item for item in request.action_definitions} if request is not None else {}
    result = []
    for raw in record.assistant.payload.get("tool_calls") or ():
        function = raw.get("function")
        name = function.get("name") if isinstance(function, dict) else None
        if not (isinstance(name, str) and 0 < len(name) <= 64 and name.isascii() and model_tool_wire_name(name) == name):
            name = None
        definition = definitions.get(name) if name is not None else None
        if definition is not None and definition.kind != "tool":
            continue
        classification: CallClassification = "unknown"
        if definition is not None:
            classification = "control" if definition.control is not None else "tool"
        elif request is not None and name is not None:
            classification = "undeclared"
        result.append(_NativeCall(raw["id"], name, classification, definition))
    return tuple(result)


def _conversation_evidence(
    call_id: str, inputs: tuple[ActionObservation | DecisionFeedback, ...],
) -> StepToolConversation:
    observation = next((item for item in reversed(inputs)
                        if isinstance(item, ActionObservation) and item.action_id == call_id), None)
    rejected = next((item for item in reversed(inputs)
                     if item.tool_rejection is not None and call_id in item.tool_rejection.call_ids), None)
    rejection = rejected.tool_rejection if rejected is not None else None
    disposition = {
        "rejection_phase": rejection.phase if rejection is not None else None,
        "rejection_scope": rejection.scope if rejection is not None else None,
        "reason_code": rejected.reason_code if isinstance(rejected, DecisionFeedback) else None,
    }
    if observation is not None:
        return StepToolConversation(
            status="rejected_before_dispatch" if rejection is not None and rejection.phase == "before_dispatch" else "observed",
            observation_status=observation.status,
            result_failed=not observation.payload["ok"] if isinstance(observation.payload.get("ok"), bool) else None,
            result_validation_failed=rejection is not None and rejection.phase == "after_result",
            local_processing=observation.mcp_load_receipt is not None,
            todo_item=observation.todo_item,
            **disposition,
        )
    if rejected is not None:
        return StepToolConversation(
            status="rejected_before_dispatch" if rejection.phase == "before_dispatch" else "feedback", **disposition,
        )
    feedback = next((item for item in reversed(inputs)
                     if isinstance(item, DecisionFeedback) and item.action_id == call_id), None)
    if feedback is not None:
        return StepToolConversation(status="feedback", reason_code=feedback.reason_code)
    return StepToolConversation(status="not_seen")


def _expected_bindings(
    call: _NativeCall, interval: ToolCallInterval | None, workspace: WorkspaceChangeOperation | None,
) -> tuple[tuple[str, ToolBindingIdentity], ...]:
    if workspace is not None:
        return tuple((mcp_tool_name(binding.server_id, binding.remote_name), binding)
                     for binding in workspace.physical_bindings if binding.server_id is not None and binding.remote_name is not None)
    if interval is not None and interval.tool_name is not None and interval.tool_binding is not None:
        return ((interval.tool_name, interval.tool_binding),)
    if call.definition is None:
        return ()
    return tuple((branch.target_name, branch.binding) for branch in call.definition.tool_branches)


def _gateway_evidence(
    conversation: StepToolConversation, events: tuple[ToolAuditSummary, ...], *,
    status: Literal["unauthorized", "unavailable", "available"], workspace: WorkspaceChangeOperation | None,
    expected: tuple[tuple[str, ToolBindingIdentity], ...],
) -> StepToolGateway:
    if status == "unauthorized":
        return StepToolGateway(status="unauthorized")
    before_dispatch = (conversation.rejection_phase == "before_dispatch"
                       or conversation.workspace_receipt_status == "rejected")
    zero = before_dispatch or conversation.local_processing
    names = tuple(name for name, _ in expected) if workspace is not None or len(expected) == 1 else ()
    workspace_unsettled = workspace is not None and (workspace.dispatching or conversation.workspace_receipt_status == "unknown")
    if status == "unavailable":
        return StepToolGateway(status="unavailable", attempts=0 if zero else None, unsettled=workspace_unsettled,
                               expected_names=names)
    if not events:
        state = "local_handled" if conversation.local_processing else "not_found"
        return StepToolGateway(status=state, attempts=0 if zero else None, unsettled=workspace_unsettled, expected_names=names)
    matched = tuple(event for event in events if any(
        event.tool_name == name and (event.binding.has_same_contract(binding) if workspace is not None
                                       else event.binding.accepts_recorded(binding))
        for name, binding in expected))
    matched_ids = tuple(event.audit_id for event in matched)
    entries = [item for event in matched for item in event.physical_attempts]
    if (len(set(matched_ids)) != len(matched_ids)
            or len({item.attempt_id for item in entries}) != len(entries)
            or (zero and entries) or conversation.local_processing):
        return StepToolGateway(status="ambiguous", unsettled=workspace_unsettled, expected_names=names)
    if workspace is None:
        if len(matched) > 1:
            return StepToolGateway(status="ambiguous", expected_names=names)
        complete = True
        unsettled = False
    else:
        observed = Counter((event.tool_name, event.binding.stable_contract()) for event in matched)
        if observed - Counter(expected):
            return StepToolGateway(status="ambiguous", unsettled=workspace_unsettled, expected_names=names)
        complete = workspace.receipt is not None and all(
            outcome == "applied" for outcome in workspace.receipt.outcomes
        ) and len(matched) == len(expected)
        unsettled = workspace_unsettled or (bool(matched) and workspace.receipt is None)
    unsettled |= any(event.artifact_ok is None for event in matched) or any(item.exited_at is None for item in entries)
    if len(matched) != len(events):
        return StepToolGateway(status="binding_unverified", known_attempts=len(entries) if entries else None,
                               unsettled=unsettled, audit_ids=matched_ids, expected_names=names)
    exact = complete and all(event.observed_attempt_count is not None for event in matched)
    count = len(entries)
    return StepToolGateway(status="recorded", attempts=count if exact or zero else None,
                           known_attempts=count if exact or zero or entries else None, unsettled=unsettled,
                           audit_ids=matched_ids, expected_names=names)


@dataclass(frozen=True, slots=True)
class _FollowingRequest:
    evidence: StepToolNextRequest
    history: FrozenRequestHistory | None = None
    direct: dict[HistoryNode, tuple[BoundRequestPart, ...]] | None = None
    summarized: dict[HistoryNode, BoundRequestPart] | None = None

    def from_call(self, trace: InteractionTrace, step_no: int, call_id: str) -> StepToolNextRequest:
        if self.history is None:
            return self.evidence
        source = HistoryNode(turn_id=trace.turn_id, kind="result", step_no=step_no, call_id=call_id)
        effective = self.history.surface.effective(source)
        matches = self.direct.get(effective, ()) if self.direct is not None else ()
        if len(matches) > 1:
            return self.evidence.model_copy(update={"status": "conflict", "result_chars": None})
        if matches:
            row = matches[0]
            direct = row.binding.role == "tool_result"
            return self.evidence.model_copy(update={
                "status": "included" if direct else "feedback",
                "position": row.part.position,
                "source_node_id": effective.id,
                "variant": ("original" if source == effective else "shortened") if direct else None,
                "result_chars": len(row.part.text.encode("utf-16-le", errors="surrogatepass")) // 2 if direct else 0,
            })
        summary = (self.summarized.get(source) or self.summarized.get(effective)) if self.summarized is not None else None
        if summary is not None:
            return self.evidence.model_copy(update={"status": "summary_reference", "position": summary.part.position,
                                                    "source_node_id": summary.sources[0].id})
        return self.evidence


def _following_request(
    load: ModelRequestReader, trace: InteractionTrace, following: ModelDecisionRecord | None,
    load_revision: RevisionReader | None,
) -> _FollowingRequest:
    if following is None:
        return _FollowingRequest(StepToolNextRequest(status="no_next_step"))
    original, evidence = read_request(load, trace.turn_id, following)
    if original is None:
        return _FollowingRequest(StepToolNextRequest(
            status="conflict" if evidence == "corrupt" else "insufficient_evidence",
            step_no=following.step_no, request_evidence=evidence,
        ))
    try:
        history = bind_request_history(trace, following, original, load_revision)
    except (ConversationOriginalMissing, FileNotFoundError):
        return _FollowingRequest(StepToolNextRequest(
            status="insufficient_evidence", step_no=following.step_no, request_evidence="missing"))
    except (ConversationOperationConflict, ValidationError, UnicodeError):
        return _FollowingRequest(StepToolNextRequest(
            status="conflict", step_no=following.step_no, request_evidence="corrupt"))
    except OSError:
        return _FollowingRequest(StepToolNextRequest(
            status="insufficient_evidence", step_no=following.step_no, request_evidence="unavailable"))
    direct: dict[HistoryNode, list[BoundRequestPart]] = {}
    for row in history.parts:
        if row.binding is not None and row.binding.role in {"tool_result", "tool_feedback"}:
            direct.setdefault(row.sources[0], []).append(row)
    return _FollowingRequest(
        StepToolNextRequest(status="not_included", step_no=following.step_no, request_evidence="available", result_chars=0),
        history, {node: tuple(parts) for node, parts in direct.items()}, history.summarized_parts(),
    )


def build_step_tool_view(
    trace: InteractionTrace, step_no: int, *, load_model_request: ModelRequestReader,
    load_revision: RevisionReader | None = None, audit_evidence: StepAuditEvidence = StepAuditEvidence("unauthorized"),
) -> StepToolView:
    """Project only committed identities, outcomes and the supplied audit sample."""
    steps = {record.step_no: record for record in trace.main_steps}
    record = steps.get(step_no)
    if record is None:
        raise ConversationOperationNotFound("conversation step not found")
    view = StepToolView(
        turn_id=trace.turn_id, step_no=step_no, invocation_id=record.invocation_id, trace_revision=trace.revision,
        step_status=record.status, call_list_status="available" if record.assistant is not None else "missing",
    )
    if record.assistant is None:
        return view
    request, declaration_evidence = read_request(load_model_request, trace.turn_id, record)
    calls = _native_calls(record, request)
    if not calls:
        return view.model_copy(update={"declaration_evidence": declaration_evidence})
    selected = (trace.inputs[index] for index in decision_input_indices(trace, record))
    inputs = tuple(item for item in selected if isinstance(item, DecisionFeedback)
                   or (isinstance(item, ActionObservation) and item.kind == "tool_result"))
    dispositions = {item.call_id: item for item in record.dispositions}
    following = min((candidate for number, candidate in steps.items() if number > step_no),
                    key=lambda candidate: candidate.step_no, default=None)
    next_request = _following_request(load_model_request, trace, following, load_revision)
    intervals = {interval.call_id: interval for interval in record.tool_intervals}
    workspace_changes = {operation.command.scope.task_id: operation for operation in trace.workspace_changes
                         if operation.origin.invocation_id == record.invocation_id
                         and operation.command.decision_turn == step_no
                         and operation.command.scope.turn_id == trace.turn_id
                         and operation.command.scope.session_id == trace.session_id
                         and operation.command.scope.principal == trace.principal}
    audited: dict[str, list[ToolAuditSummary]] = {}
    for row in sorted(audit_evidence.rows, key=lambda item: item.audit_id):
        if row.invocation_id == record.invocation_id:
            audited.setdefault(row.tool_call_id, []).append(row)
    rows = []
    for call in calls:
        conversation = _conversation_evidence(call.call_id, inputs)
        interval = intervals.get(call.call_id)
        if call.call_id in dispositions:
            conversation = conversation.model_copy(update={"status": "observed", "observation_status": "succeeded",
                                                         "result_failed": False, "local_processing": True})
        elif call.classification == "control" or (interval is not None and interval.local_handler):
            conversation = conversation.model_copy(update={"local_processing": True})
        workspace = workspace_changes.get(call.call_id)
        if workspace is not None:
            conversation = conversation.model_copy(update={
                "workspace_receipt_status": workspace.receipt.status if workspace.receipt is not None else None,
                "todo_item": workspace.command.todo_item,
            })
        gateway = _gateway_evidence(conversation, tuple(audited.get(call.call_id, ())),
            status=audit_evidence.status, workspace=workspace, expected=_expected_bindings(call, interval, workspace))
        rows.append(StepToolCall(
            model_tool_name=call.name, call_id=call.call_id, classification=call.classification,
            gateway=gateway, conversation=conversation, interval=interval,
            next_request=next_request.from_call(trace, step_no, call.call_id),
        ))
    return view.model_copy(update={"declaration_evidence": declaration_evidence, "calls": tuple(rows)})
