"""Typed committed references shared by session writers, projections and readers."""

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from personal_agent.application.conversation.observation.activity import ActivityChange
from personal_agent.application.conversation.observation.visible_messages import (
    MessageSlot,
)
from personal_agent.application.conversation.plan_mode import PlanChange
from personal_agent.application.conversation.session_inbox import DeliveryStatus
from personal_agent.application.conversation.todo import TodoVersionRef
from personal_agent.application.workspace.sandbox import SandboxSelection
from personal_agent.kernel.contracts.scope import TurnId
from personal_agent.plugins.llm.llm.session_model import SessionModelChange

from .records import PluginRecord, RecordSchemas, StoredRecord


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


TaskTurnPhase = Literal["started", "waiting", "delivered"]


class TurnChange(_Record):
    kind: Literal["turn"] = "turn"
    turn_id: TurnId
    revision: int
    number: int
    started: bool = False
    closed_steps: tuple[int, ...] = ()
    waiting: bool = False
    deferred_closed: bool = False
    job_origin: TurnId | None = None
    job_deliveries: tuple[str, ...] = ()
    task_origin: TurnId | None = None
    task_phase: TaskTurnPhase | None = None
    message_slots: tuple[MessageSlot, ...] = ()

    @property
    def affects_lifecycle(self) -> bool:
        return self.started or self.deferred_closed or bool(self.closed_steps) or any(
            slot.kind in {"supplement", "answer", "notice"} for slot in self.message_slots
        )


class InputChange(_Record):
    kind: Literal["input"] = "input"
    client_request_id: str
    sequence: int
    mode: Literal["steer", "followup"]
    state: DeliveryStatus
    target_turn_id: TurnId | None = None
    bound_turn_id: TurnId | None = None
    after_step: int | None = None
    reason: str | None = None


class GoalChange(_Record):
    kind: Literal["goal"] = "goal"
    version: int
    rounds_started: int = 0
    operation: str


class DeferredChange(_Record):
    kind: Literal["job", "activation"] = "job"
    origin_turn_id: TurnId
    delivery_id: str
    state: Literal["received", "claimed"]
    turn_id: TurnId | None = None
    step_no: int | None = None
    revision: int | None = None


class TodoChange(_Record):
    kind: Literal["todo"] = "todo"
    todo_ref: TodoVersionRef
    trace_revision: int = Field(ge=1)


class SessionSandboxModeChanged(_Record):
    kind: Literal["sandbox_mode"] = "sandbox_mode"
    selection: SandboxSelection


PublicChange = Annotated[
    TurnChange | InputChange | GoalChange | DeferredChange | ActivityChange | SessionModelChange | PlanChange | TodoChange
    | SessionSandboxModeChanged,
    Field(discriminator="kind"),
]


Change = PublicChange | PluginRecord
_StoredChange = Annotated[PublicChange | StoredRecord, Field(discriminator="kind")]
_BATCH = TypeAdapter(tuple[_StoredChange, ...])
_PUBLIC = TypeAdapter(PublicChange)


def public_change(raw: str) -> PublicChange:
    """Resolve an indexed reference that must never point at a private record."""
    return _PUBLIC.validate_json(raw)


@dataclass(frozen=True, slots=True)
class SessionCommit:
    seq: int
    items: tuple[Change, ...]


class CommitCodec:
    def __init__(self, schemas: RecordSchemas) -> None:
        self._schemas = schemas
        self.record_identity = schemas.identity

    def encode(self, items: tuple[Change, ...]) -> str:
        stored = tuple(self._schemas.pack(item) if isinstance(item, PluginRecord) else item for item in items)
        return _BATCH.dump_json(stored, warnings="error").decode()

    def decode(self, seq: int, raw: str) -> SessionCommit:
        items: list[Change] = []
        for stored in _BATCH.validate_json(raw):
            item = self._schemas.unpack(stored) if isinstance(stored, StoredRecord) else stored
            if item is not None:
                items.append(item)
        return SessionCommit(seq, tuple(items))
