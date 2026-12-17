"""Conversation-owned user delivery contracts."""

from typing import Annotated, Literal
from hashlib import sha256
from dataclasses import dataclass
import json

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.tool import AgentPreset, PluginName
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId, TurnId

from .models import ConversationMessage, InteractionTrace, WebFollowupSource
from .errors import ConversationOperationNotFound, ConversationWriterBusy


def submitted_turn_id(principal: AuthenticatedPrincipal, session_id: SessionId, client_request_id: str) -> TurnId:
    identity = json.dumps([principal.tenant_id, principal.user_id, session_id, client_request_id], separators=(",", ":"))
    return f"turn_{sha256(identity.encode('utf-8')).hexdigest()[:24]}"


class _UserInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    client_request_id: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=20_000)

    @field_validator("text")
    @classmethod
    def nonblank(cls, text: str) -> str:
        if not text.strip():
            raise ValueError("请输入消息")
        return text


class FollowupInput(_UserInput):
    mode: Literal["followup"] = "followup"
    input_artifact_refs: tuple[ResourceRef, ...] = ()
    create_session: bool = False
    plan_mode: bool = False
    preset: PluginName | None = None

    @model_validator(mode="after")
    def creation_only(self):
        if self.preset is not None and not self.create_session:
            raise ValueError("只允许创建会话时选择预设")
        return self


class SteerInput(_UserInput):
    mode: Literal["steer"] = "steer"
    target_turn_id: TurnId


SessionInput = Annotated[FollowupInput | SteerInput, Field(discriminator="mode")]
DeliveryStatus = Literal["queued", "bound", "withdrawn", "undelivered"]


class SessionInputReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    client_request_id: str
    session_id: SessionId
    sequence: int
    mode: Literal["followup", "steer"]
    state: DeliveryStatus
    target_turn_id: TurnId | None = None
    bound_turn_id: TurnId | None = None
    after_step: int | None = None
    reason: str | None = None
    blocked_by_turn_id: TurnId | None = None
    text: str | None = None
    input_artifact_refs: tuple[ResourceRef, ...] = ()


class SessionInputConflict(RuntimeError):
    def __init__(self, code: str, turn_id: TurnId | None = None):
        super().__init__(code)
        self.code = code
        self.turn_id = turn_id


class PendingWebTurn(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    turn_id: TurnId
    principal: AuthenticatedPrincipal
    session_id: SessionId
    client_request_id: str
    message: ConversationMessage
    create_session: bool
    agent_binding: AgentPreset
    input_artifact_refs: tuple[ResourceRef, ...] = ()

    def response_args(self) -> dict:
        return dict(
            session_id=self.session_id, principal=self.principal, source_platform="web",
            client_request_id=self.client_request_id, message=self.message, create_session=self.create_session,
            input_artifact_refs=self.input_artifact_refs,
        )


class WebInputUnavailable(RuntimeError):
    """The Web driver raced with withdrawal of its queued input."""


def check_followup_claim(trace: InteractionTrace, first: PendingWebTurn | None) -> None:
    if first is None:
        if isinstance(trace.input_source, WebFollowupSource):
            raise WebInputUnavailable("用户输入已撤回或未受理")
        return
    if first.turn_id != trace.turn_id:
        raise ConversationWriterBusy("会话有更早受理的用户输入")
    if (not isinstance(trace.input_source, WebFollowupSource)
            or trace.input_source.client_request_id != first.client_request_id
            or trace.messages[-1] != first.message or trace.input_artifact_refs != first.input_artifact_refs
            or trace.requested_session_creation != first.create_session
            or first.agent_binding != trace.agent_binding):
        raise SessionInputConflict("request_conflict", trace.turn_id)


@dataclass(frozen=True, slots=True)
class _MemoryInput:
    receipt: SessionInputReceipt
    digest: str
    pending: SessionInput | None
    binding: AgentPreset


class MemorySessionInbox:
    """Reference storage behind the in-memory Journal's transaction lock."""

    def __init__(self) -> None:
        self._items: dict[tuple[AuthenticatedPrincipal, SessionId, str], _MemoryInput] = {}

    def read(self, owner: AuthenticatedPrincipal, session: SessionId, key: str, replay: SessionInput | None = None):
        record = self._items.get((owner, session, key))
        if record is not None and replay is not None and record.digest != canonical_digest(replay):
            raise SessionInputConflict("request_conflict")
        return record

    def rows(self, owner: AuthenticatedPrincipal, session: SessionId) -> tuple[_MemoryInput, ...]:
        return tuple(item for (principal, session_id, _), item in self._items.items()
                     if (principal, session_id) == (owner, session))

    def append(self, owner: AuthenticatedPrincipal, session: SessionId, item: SessionInput,
               binding: AgentPreset) -> SessionInputReceipt:
        follow = isinstance(item, FollowupInput)
        receipt = SessionInputReceipt(client_request_id=item.client_request_id, session_id=session,
            sequence=len(self._items) + 1, mode=item.mode, state="queued", text=item.text,
            target_turn_id=None if follow else item.target_turn_id, input_artifact_refs=item.input_artifact_refs if follow else ())
        self._items[owner, session, item.client_request_id] = _MemoryInput(receipt, canonical_digest(item), item, binding)
        return receipt

    def settle(self, owner: AuthenticatedPrincipal, session: SessionId, key: str, state: DeliveryStatus,
               *, turn_id: TurnId | None = None, step: int | None = None, reason: str | None = None) -> SessionInputReceipt:
        existing = self._items.get((owner, session, key))
        if existing is None:
            raise ConversationOperationNotFound("输入不存在")
        previous = existing.receipt
        if previous.state == "withdrawn" and state == "withdrawn":
            return previous
        if previous.state != "queued":
            raise SessionInputConflict("already_bound" if previous.state == "bound" else previous.state,
                                       previous.bound_turn_id or previous.target_turn_id)
        receipt = previous.model_copy(update={"state": state, "bound_turn_id": turn_id, "after_step": step,
            "reason": reason, "text": None, "input_artifact_refs": ()})
        self._items[owner, session, key] = _MemoryInput(receipt, existing.digest, None, existing.binding)
        return receipt

    def sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]:
        return tuple(dict.fromkeys((owner, session) for (owner, session, _), item in self._items.items()
                                  if item.receipt.state in {"queued", "bound"}))

    def head(self, owner: AuthenticatedPrincipal, session: SessionId) -> FollowupInput | None:
        return next((row.pending for row in self.rows(owner, session) if isinstance(row.pending, FollowupInput)), None)
