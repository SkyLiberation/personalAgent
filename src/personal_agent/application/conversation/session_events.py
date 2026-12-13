"""Project ordered lifecycle events from committed turn facts."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Lock
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.subscriptions import Bindings
from personal_agent.kernel.timing import ProcessInstant

from .context_materialization import materialize_interaction_inputs
from .interaction_projection import project_interaction_inputs, render_interaction_input
from .model_history import decision_input_indices
from .models import (
    ActionObservation,
    DecisionFeedback,
    InteractionTrace,
    ModelDecisionRecord,
    TerminalDisposition,
)


class _Fact(BaseModel):
    """The durable identity is (scope, seq). Revision identifies the snapshot read."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    scope: ExecutionScope
    seq: int = Field(ge=1)


class TurnStartEvent(_Fact):
    """Notification that a Conversation Turn has been registered."""

    type: Literal["turn/start"] = "turn/start"


class UserMessageEvent(_Fact):
    """Notification of original user text committed to a Conversation Turn."""

    type: Literal["user/message"] = "user/message"
    content: str = Field(min_length=1)
    source: Literal["user", "steering"]


class StepEvent(_Fact):
    type: str
    step: int = Field(ge=1)
    revision: int = Field(ge=1)


class StepStartEvent(StepEvent):
    started_at: ProcessInstant | None
    type: Literal["step/start"] = "step/start"


class AssistantMessageEvent(StepEvent):
    assembled_at: ProcessInstant | None
    type: Literal["assistant/message"] = "assistant/message"
    content: str | None
    call_ids: tuple[str, ...]


class StepEndEvent(StepEvent):
    type: Literal["step/end"] = "step/end"


class _ToolEvent(StepEvent):
    call_id: str
    name: str
    arguments: str


class ToolCallEvent(_ToolEvent):
    source_seq: int = Field(ge=1)
    disposition: Literal["paired", "rejected", "accepted", "deferred", "unpaired"]

    type: Literal["tool/call"] = "tool/call"


class ToolResultEvent(_ToolEvent):
    source_seq: int = Field(ge=1)
    status: Literal["succeeded", "failed", "running", "cancelled", "unknown"]
    dispatch_settled: bool

    type: Literal["tool/result"] = "tool/result"
    result: str


class TurnEndEvent(_Fact):
    type: Literal["turn/end"] = "turn/end"
    revision: int = Field(ge=1)
    disposition: TerminalDisposition


SessionEvent = (TurnStartEvent | UserMessageEvent | StepStartEvent | AssistantMessageEvent
                | ToolCallEvent | ToolResultEvent | StepEndEvent | TurnEndEvent)
SessionConsumer = Callable[[SessionEvent], None]


_State = TypeVar("_State")
_Output = TypeVar("_Output")


class TurnProjection(Generic[_State, _Output]):
    """Fold an ordered subscription by turn. Publish outside the state lock."""

    def __init__(
        self,
        reduce: Callable[[_State | None, SessionEvent], tuple[_State | None, _Output | None]],
        publish: Callable[[_Output], None],
    ) -> None:
        self._reduce = reduce
        self._publish = publish
        self._states: dict[ExecutionScope, _State] = {}
        self._lock = Lock()

    def __call__(self, event: SessionEvent) -> None:
        # A driver/reader serializes events for the same scope, including retries.
        with self._lock:
            previous = self._states.get(event.scope)
        state, output = self._reduce(previous, event)
        if output is not None:
            self._publish(output)
        with self._lock:
            if state is None or isinstance(event, TurnEndEvent):
                self._states.pop(event.scope, None)
            else:
                self._states[event.scope] = state


def _step_events(
    trace: InteractionTrace, record: ModelDecisionRecord, prompts: PromptCatalog, seq: int,
) -> Iterator[StepStartEvent | AssistantMessageEvent | ToolCallEvent | ToolResultEvent]:
    assert record.step_no is not None
    scope, step, revision = trace.turn_scope, record.step_no, trace.revision
    yield StepStartEvent(seq=seq, started_at=record.step_started_at, scope=scope, step=step, revision=revision)
    assistant = record.assistant
    if assistant is None:
        return
    seq += 1
    assistant_seq = seq
    yield AssistantMessageEvent(seq=seq, assembled_at=record.assistant_assembled_at, scope=scope, step=step, revision=revision,
                                content=assistant.visible_text, call_ids=assistant.call_ids)
    if not assistant.call_ids:
        return
    indices = decision_input_indices(trace, record)
    observations = {
        item.action_id: item for index in indices
        if isinstance(item := trace.inputs[index], ActionObservation) and item.kind == "tool_result"
    }
    rejected = {call_id for index in indices
                if isinstance((fact := trace.inputs[index]), (DecisionFeedback, ActionObservation))
                and (rejection := fact.tool_rejection) is not None and rejection.phase == "before_dispatch"
                for call_id in rejection.call_ids}
    rejected.update(item.request_id for item in trace.mcp_approvals
                    if item.command.origin.invocation_id == record.invocation_id and item.decision == "reject")
    controls = {item.call_id: item.status for item in record.dispositions}
    for call in assistant.payload.get("tool_calls") or ():
        function = call.get("function")
        if not isinstance(function, dict) or not isinstance(function.get("name"), str):
            continue
        arguments = function.get("arguments")
        if not isinstance(arguments, str):
            continue
        seq += 1
        call_id = call["id"]
        item = observations.get(call_id)
        disposition = ("paired" if item is not None else "rejected" if call_id in rejected
                       else controls.get(call_id, "unpaired"))
        yield ToolCallEvent(seq=seq, source_seq=assistant_seq, disposition=disposition,
                            scope=scope, step=step, revision=revision, call_id=call_id,
                            name=function["name"], arguments=arguments)
        if item is None:
            continue
        bounded = materialize_interaction_inputs((item,), prompts=prompts)
        projected, = project_interaction_inputs(bounded)
        seq += 1
        yield ToolResultEvent(
            seq=seq, source_seq=seq - 1, status=item.status, dispatch_settled=item.payload.get("dispatch_settled") is not False,
            scope=scope, step=step, revision=revision,
            call_id=item.action_id, name=item.capability_id, arguments=arguments,
            result=render_interaction_input(projected, prompts=prompts, native_tool_result=True),
        )


@dataclass(slots=True)
class TurnLifecycle:
    """Position for one turn. Move each boundary only after successful consumption."""

    seq: int = 0
    revision: int = 0
    started: bool = False
    original_sent: bool = False
    step_offset: int = 0
    ended: bool = False
    step: int = 0
    supplements: int = 0

    def advance(self, trace: InteractionTrace, consume: SessionConsumer, prompts: PromptCatalog, *,
                terminal: TerminalDisposition | None = None) -> None:
        # Deferred state may finish at a later session commit without a new trace revision.
        if self.ended or trace.revision < self.revision or (trace.revision == self.revision and terminal is None):
            return
        scope = trace.turn_scope
        if not self.started:
            consume(TurnStartEvent(seq=self.seq + 1, scope=scope))
            self.seq += 1
            self.started = True
        if not self.original_sent and (text := trace.initial_user_text) is not None:
            consume(UserMessageEvent(seq=self.seq + 1, scope=scope, content=text, source="user"))
            self.seq += 1
            self.original_sent = True
        self._supplements(trace, consume)
        for record in trace.settled_after(self.step):
            for index, event in enumerate(_step_events(trace, record, prompts, self.seq - self.step_offset + 1)):
                if index >= self.step_offset:
                    consume(event)
                    self.seq += 1
                    self.step_offset += 1
            assert record.step_no is not None
            consume(StepEndEvent(seq=self.seq + 1, scope=scope, step=record.step_no, revision=trace.revision))
            self.seq += 1
            self.step = record.step_no
            self.step_offset = 0
            self._supplements(trace, consume)
        if terminal is not None:
            consume(TurnEndEvent(seq=self.seq + 1, scope=scope, revision=trace.revision, disposition=terminal))
            self.seq += 1
            self.ended = True
        self.revision = trace.revision

    def _supplements(self, trace: InteractionTrace, consume: SessionConsumer) -> None:
        while self.supplements < len(trace.steering):
            item = trace.steering[self.supplements]
            if item.after_step > self.step:
                break
            consume(UserMessageEvent(seq=self.seq + 1, scope=trace.turn_scope, content=item.text, source="steering"))
            self.seq += 1
            self.supplements += 1


class TurnSubscriptions:
    """Only the journal knows when a turn has actually committed its end."""

    def __init__(self) -> None:
        self._positions = Bindings[dict[ExecutionScope, TurnLifecycle]]()

    def __bool__(self) -> bool:
        return bool(self._positions)

    @contextmanager
    def subscribe(self) -> Iterator[dict[ExecutionScope, TurnLifecycle]]:
        positions: dict[ExecutionScope, TurnLifecycle] = {}
        with self._positions.bind(positions):
            try:
                yield positions
            finally:
                positions.clear()

    def release(self, scope: ExecutionScope) -> None:
        for positions in self._positions:
            positions.pop(scope, None)
