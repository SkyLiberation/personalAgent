"""Opt-in evaluation timeline. Record arrival order without prompts, tool payloads or paths."""

from collections.abc import Callable
from pathlib import Path
from threading import Lock
from time import monotonic_ns
from typing import Literal

from pydantic import BaseModel

from personal_agent.application.conversation.agent_events import (
    AgentCreated,
    AgentDisposed,
    AgentError,
    AgentRequest,
    AgentRequestError,
    AssistantStream,
    InboxClaimed,
    AgentEvent,
    AgentPreStep,
    AgentStatus,
    AgentTurnStopping,
)
from personal_agent.application.conversation.session_events import (
    AssistantMessageEvent,
    SessionEvent,
    StepStartEvent,
    StepEvent,
    ToolCallEvent,
    ToolResultEvent,
    TurnEndEvent,
)
from personal_agent.capabilities.events import CapabilityEvent, ModelGeneration, ToolCatalog
from personal_agent.kernel.timing import ProcessInstant
from personal_agent.kernel.contracts.scope import SessionId, TurnId


class TimelineEntry(BaseModel):
    observed_ns: int
    session_id: SessionId
    turn_id: TurnId
    domain: Literal["agent", "capability", "session"]
    event: str
    status: str | None = None
    step: int | None = None
    after_step: int | None = None
    revision: int | None = None
    call_id: str | None = None
    invocation_id: str | None = None
    activation_id: str | None = None
    attempt_id: str | None = None
    chunk: int | None = None
    tool_count: int | None = None
    attempt: int | None = None
    seq: int | None = None
    source_seq: int | None = None
    dispatch_settled: bool | None = None
    occurred_at: ProcessInstant | None = None


def _entry(event: AgentEvent | CapabilityEvent | SessionEvent) -> TimelineEntry:
    scope = event.scope
    assert scope.session_id and scope.turn_id
    domain = "capability" if isinstance(event, CapabilityEvent) else "agent" if isinstance(event, AgentEvent) else "session"
    row = TimelineEntry(observed_ns=monotonic_ns(), domain=domain, event=event.type,
                        session_id=scope.session_id, turn_id=scope.turn_id)
    if isinstance(event, CapabilityEvent):
        row.status, row.attempt = event.phase, event.attempt
        if isinstance(event.operation, (ModelGeneration, ToolCatalog)):
            row.invocation_id = event.operation.invocation_id
            if isinstance(event.operation, ToolCatalog):
                row.tool_count = event.operation.count
        else:
            row.call_id = event.operation.call_id
    elif isinstance(event, AgentEvent):
        if isinstance(event, (AgentCreated, AgentDisposed)):
            row.activation_id = event.activation_id
        elif isinstance(event, AgentStatus):
            row.status = event.status
        elif isinstance(event, AgentError):
            row.status = event.error_type
        elif isinstance(event, AgentPreStep):
            row.after_step, row.revision = event.after_step, event.revision
        elif isinstance(event, AgentTurnStopping):
            row.step = event.step
        elif isinstance(event, AgentRequest):
            row.step, row.invocation_id = event.step, event.invocation_id
        elif isinstance(event, AgentRequestError):
            row.status = event.reason
        elif isinstance(event, AssistantStream):
            row.invocation_id, row.attempt_id, row.chunk = event.invocation_id, event.attempt_id, event.chunk
        elif isinstance(event, InboxClaimed):
            row.after_step = event.after_step
    else:
        row.seq = event.seq
        if isinstance(event, StepEvent):
            row.step, row.revision = event.step, event.revision
        elif isinstance(event, TurnEndEvent):
            row.status, row.revision = event.disposition, event.revision
        if isinstance(event, StepStartEvent):
            row.occurred_at = event.started_at
        elif isinstance(event, AssistantMessageEvent):
            row.occurred_at = event.assembled_at
        elif isinstance(event, (ToolCallEvent, ToolResultEvent)):
            row.call_id, row.source_seq = event.call_id, event.source_seq
            if isinstance(event, ToolResultEvent):
                row.status, row.dispatch_settled = event.status, event.dispatch_settled
            else:
                row.status = event.disposition
    return row


def build_event_observer(output: Path) -> Callable[[AgentEvent | CapabilityEvent | SessionEvent], None]:
    path = output / "event-timeline.jsonl"
    lock = Lock()

    def observe(event: AgentEvent | CapabilityEvent | SessionEvent) -> None:
        with lock, path.open("a", encoding="utf-8") as sink:
            sink.write(_entry(event).model_dump_json(exclude_none=True) + "\n")

    return observe
