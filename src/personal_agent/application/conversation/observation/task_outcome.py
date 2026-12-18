"""Read the committed, user-visible history of one original request."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from personal_agent.kernel.contracts.background import CompletionStatus, DeferredWorkRef, ParentTaskBinding
from personal_agent.kernel.contracts.scope import SessionId, TurnId

from personal_agent.plugins.core.session_data.commits import TaskTurnPhase
from .session_observation import (
    ObservedTurn, ObservationCursors, ObservationCursorError, TurnObservationFact,
)
from .visible_messages import VisibleMessage


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TaskSource(_Record):
    seq: int = Field(ge=1)
    ordinal: int = Field(ge=0)
    item_no: int = Field(default=0, ge=0)
    turn_id: TurnId
    revision: int | None = Field(default=None, ge=1)


class TaskRequest(_Record):
    text: str
    source: TaskSource


class TaskSupplement(_Record):
    kind: Literal["supplement"] = "supplement"
    source: TaskSource
    client_request_id: str
    after_step: int
    text: str


class TaskWork(_Record):
    kind: Literal["work"] = "work"
    source: TaskSource
    work: DeferredWorkRef
    delivery_id: str
    version: int = Field(ge=1)
    state: Literal["received", "claimed"]
    status: CompletionStatus
    summary: str
    consumer_turn_id: TurnId | None = None
    step_no: int | None = None


class TaskTurn(_Record):
    kind: Literal["turn"] = "turn"
    source: TaskSource
    phase: TaskTurnPhase
    turn: ObservedTurn


class TaskMessage(_Record):
    kind: Literal["message"] = "message"
    source: TaskSource
    message: VisibleMessage


TaskEntry = Annotated[TaskSupplement | TaskWork | TaskTurn | TaskMessage, Field(discriminator="kind")]


class TaskOutcomePage(_Record):
    session_id: SessionId
    origin_turn_id: TurnId
    as_of_seq: int
    cursor: str
    next: str | None = None
    request: TaskRequest
    items: tuple[TaskEntry, ...]


@dataclass(frozen=True, slots=True)
class TaskTurnFact:
    source: TaskSource
    phase: TaskTurnPhase
    fact: TurnObservationFact


@dataclass(frozen=True, slots=True)
class TaskOutcomeRead:
    as_of_seq: int
    request: TaskRequest
    entries: tuple[TaskTurnFact | TaskWork | TaskSupplement | TaskMessage, ...]
    has_more: bool


class TaskWatermarkExpired(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class TaskPagePosition:
    watermark: int
    seq: int
    ordinal: int
    item_no: int

    def encode(self, cursors: ObservationCursors, task: ParentTaskBinding) -> str:
        return cursors.encode_task(task, (self.watermark, self.seq, self.ordinal, self.item_no))

    @classmethod
    def decode(cls, cursors: ObservationCursors, task: ParentTaskBinding, token: str) -> "TaskPagePosition":
        return cls(*cursors.decode_task(task, token))


class TaskOutcomeReader(Protocol):
    def read(self, task: ParentTaskBinding, *, watermark: int | None, after: TaskPagePosition | None,
             limit: int) -> TaskOutcomeRead: ...


class TaskOutcomes:
    def __init__(self, reader: TaskOutcomeReader, cursors: ObservationCursors,
                 project_turn: Callable[[TurnObservationFact], ObservedTurn]) -> None:
        self._reader = reader
        self._cursors = cursors
        self._project_turn = project_turn

    def read(self, task: ParentTaskBinding, *, at: str | None, after: str | None, limit: int) -> TaskOutcomePage:
        watermark = self._cursors.decode(task.principal, task.session_id, at) if at is not None else None
        position = TaskPagePosition.decode(self._cursors, task, after) if after is not None else None
        if position is not None:
            if watermark is not None and watermark != position.watermark:
                raise ObservationCursorError("分页游标与会话水位不一致")
            watermark = position.watermark
        page = self._reader.read(task, watermark=watermark, after=position, limit=limit)
        items = tuple(self._project(entry) if isinstance(entry, TaskTurnFact) else entry for entry in page.entries)
        final = items[-1].source if page.has_more else None
        next_page = (TaskPagePosition(page.as_of_seq, final.seq, final.ordinal, final.item_no).encode(self._cursors, task)
                     if final is not None else None)
        return TaskOutcomePage(session_id=task.session_id, origin_turn_id=task.turn_id, as_of_seq=page.as_of_seq,
            cursor=self._cursors.encode(task.principal, task.session_id, page.as_of_seq),
            next=next_page, request=page.request, items=items)

    def _project(self, entry: TaskTurnFact) -> TaskTurn:
        turn = self._project_turn(entry.fact)
        return TaskTurn(source=entry.source, phase=entry.phase, turn=turn.model_copy(update={
            "resources": turn.resources if entry.phase == "delivered" else (),
            "input_artifacts": (),
        }))
