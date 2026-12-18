"""Conversation-owned user delivery contracts."""

from typing import Annotated, Literal
from hashlib import sha256
import json

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.tool import AgentPreset, PluginName
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId, TurnId

from .deferred_results import DeferredTurnState
from .models import ConversationMessage, InteractionTrace, WebFollowupSource
from .errors import ConversationWriterBusy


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


def input_blocker(trace: InteractionTrace, state: DeferredTurnState | None) -> str | None:
    if trace.pending_question is not None:
        return "question_required"
    if trace.pending_mcp_approval is not None:
        return "confirmation_required"
    if trace.pending_plan_review is not None or any(item.receipt is None for item in trace.workspace_changes):
        return "confirmation_required"
    if any(item.receipt.status == "unknown" for item in trace.workspace_changes):
        return "unknown_execution"
    mcp_writes = {dispatch.action_id for dispatch in trace.mcp_write_dispatches}
    if any(getattr(item, "status", None) == "unknown" and getattr(item, "action_id", None) in mcp_writes
           for item in trace.inputs):
        return "unknown_execution"
    if trace.workspace_changes and trace.workspace_changes[-1].receipt.status in {"rejected", "blocked"}:
        return "unknown_execution" if trace.has_unsettled_commands else None
    if trace.final_message is None:
        return "waiting_results" if state is not None and state.waiting is not None else "running"
    return "unknown_execution" if trace.has_unsettled_commands else None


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
