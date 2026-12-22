"""Typed committed references shared by session writers, projections and readers."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.observation.activity import ActivityChange
from personal_agent.application.conversation.observation.visible_messages import (
    MessageSlot,
)
from personal_agent.application.conversation.plan_mode import PlanChange
from personal_agent.application.conversation.session_inbox import DeliveryStatus
from personal_agent.application.conversation.todo import TodoVersionRef
from personal_agent.application.workspace.sandbox import SandboxSelection
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    SessionId,
    TurnId,
)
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


_FORMAT = 1


class StoredCommit(_Record):
    """Validate the complete batch before resolving an index into its original ordinals."""

    version: int = Field(strict=True, ge=_FORMAT, le=_FORMAT)
    items: tuple[_StoredChange, ...] = Field(min_length=1)

    def public_at(self, ordinal: int) -> PublicChange:
        if not 0 <= ordinal < len(self.items) or isinstance(self.items[ordinal], StoredRecord):
            raise ConversationOperationConflict("公开索引缺少对应的会话事件")
        return self.items[ordinal]

    def turn_at(self, ordinal: int) -> TurnChange:
        item = self.public_at(ordinal)
        if not isinstance(item, TurnChange):
            raise ConversationOperationConflict("轮次索引指向错误的事件类型")
        return item


Scope = tuple[str, str, SessionId]


def scope_key(principal: AuthenticatedPrincipal, session_id: SessionId) -> Scope:
    return principal.tenant_id, principal.user_id, session_id


@dataclass(frozen=True, slots=True)
class SessionCommit:
    seq: int
    items: tuple[Change, ...]

    @property
    def public_items(self) -> tuple[PublicChange, ...]:
        return tuple(item for item in self.items if not isinstance(item, PluginRecord))


class CommitCodec:
    def __init__(self, schemas: RecordSchemas) -> None:
        self._schemas = schemas
        self.record_identity = canonical_digest((_FORMAT, schemas.identity))

    def encode(self, items: tuple[Change, ...]) -> str:
        stored = tuple(self._schemas.pack(item) if isinstance(item, PluginRecord) else item for item in items)
        return StoredCommit(version=_FORMAT, items=stored).model_dump_json(warnings="error")

    def page(self, after: int, rows: Sequence[tuple[int, str]]) -> tuple[SessionCommit, ...]:
        """Never expose a partial page across a gap. Consumers reset or refuse recovery."""
        if any(seq != expected for expected, (seq, _) in enumerate(rows, after + 1)):
            return ()
        return tuple(self.decode(seq, raw) for seq, raw in rows)

    def decode(self, seq: int, raw: str) -> SessionCommit:
        items: list[Change] = []
        for stored in StoredCommit.model_validate_json(raw).items:
            item = self._schemas.unpack(stored) if isinstance(stored, StoredRecord) else stored
            if item is not None:
                items.append(item)
        return SessionCommit(seq, tuple(items))


class SessionAppend:
    """Append-only access to the current transaction's ordered session changes."""

    def __init__(self, scope: Scope) -> None:
        self._scope = scope
        self._items: list[Change] | None = []

    def append(self, change: Change) -> None:
        if self._items is None:
            raise RuntimeError("会话追加事务已结束")
        self._items.append(change)

    def _seal(self) -> tuple[Scope, tuple[Change, ...]] | None:
        items, self._items = self._items, None
        return (self._scope, tuple(items)) if items else None


class CommitBatch:
    """One transaction can append to at most one session. Seal on commit or rollback."""

    def __init__(self, *, write: bool) -> None:
        self._write = write
        self._closed = False
        self._session: SessionAppend | None = None

    def session(self, scope: Scope) -> SessionAppend:
        if self._closed or not self._write:
            raise RuntimeError("会话追加需要有效的写事务")
        if self._session is None:
            self._session = SessionAppend(scope)
        elif self._session._scope != scope:
            raise ConversationOperationConflict("一个写事务只能向同一会话追加变更")
        return self._session

    def seal(self) -> tuple[Scope, tuple[Change, ...]] | None:
        self._closed = True
        return self._session._seal() if self._session is not None else None
