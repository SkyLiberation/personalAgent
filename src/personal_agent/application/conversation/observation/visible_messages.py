"""Stable identities for messages derived from committed Conversation facts."""

from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from personal_agent.kernel.contracts.scope import TurnId
from personal_agent.kernel.prompts import DEFAULT_PROMPTS

from ..deferred_results import AWAIT_RESULTS, DEFERRED_CLOSED_TEXT, WAITING_TEXT
from ..interaction_views import pending_interaction
from ..models import ActionObservation, InteractionTrace
from ..workspace_changes import WORKSPACE_RECEIPT_TEXT


VisibleMessageKind = Literal["request", "supplement", "question_reply", "progress", "waiting", "answer", "notice"]


class MessageSlot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: VisibleMessageKind
    slot: str = Field(min_length=1)
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @property
    def belongs_in_task_timeline(self) -> bool:
        return self.kind not in ("request", "supplement")


class VisibleMessageSource(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    turn_id: TurnId
    revision: int = Field(ge=1)
    seq: int = Field(ge=1)
    ordinal: int = Field(ge=0)
    item_no: int = Field(ge=1)
    slot: str


class VisibleMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: VisibleMessageKind
    text: str
    source: VisibleMessageSource


@dataclass(frozen=True, slots=True)
class MessageDraft:
    kind: VisibleMessageKind
    slot: str
    text: str

    def reference(self) -> MessageSlot:
        return MessageSlot(kind=self.kind, slot=self.slot, digest=sha256(self.text.encode()).hexdigest())


def _progress(trace: InteractionTrace) -> tuple[MessageDraft, ...]:
    messages = []
    for index, item in enumerate(trace.inputs):
        if not isinstance(item, ActionObservation) or item.capability_id != AWAIT_RESULTS or item.status != "succeeded":
            continue
        data = item.payload.get("data")
        if not isinstance(data, dict) or data.get("wait_status") != "registered":
            continue
        text = data.get("progress")
        messages.append(MessageDraft("progress", f"progress:{index}", text) if isinstance(text, str) and text
                        else MessageDraft("waiting", f"progress:{index}", WAITING_TEXT))
    return tuple(messages)


def _turn_notice(trace: InteractionTrace, *, waiting: bool, deferred_closed: bool,
                 progress: tuple[MessageDraft, ...]) -> MessageDraft | None:
    if (pending := pending_interaction(trace)) is not None:
        return MessageDraft("notice", f"{pending.type}:{pending.request_id}", pending.notice(DEFAULT_PROMPTS))
    if trace.final_message is not None:
        return MessageDraft("answer", "answer", trace.final_message.message)
    if trace.workspace_changes:
        receipt = trace.workspace_changes[-1].receipt
        if receipt is not None and receipt.status in WORKSPACE_RECEIPT_TEXT:
            return MessageDraft("notice", f"workspace-receipt:{receipt.command_digest}", WORKSPACE_RECEIPT_TEXT[receipt.status])
    if deferred_closed:
        return MessageDraft("notice", "deferred-closed", DEFERRED_CLOSED_TEXT)
    if waiting and not progress:
        return MessageDraft("waiting", f"wait:{trace.current_step_no}", WAITING_TEXT)
    return None


def visible_message_drafts(trace: InteractionTrace, *, waiting: bool, deferred_closed: bool) -> tuple[MessageDraft, ...]:
    progress = _progress(trace)
    originals = ((MessageDraft("request", "request", trace.messages[-1].content),)
                 if trace.goal_round is None and trace.job_result is None and trace.messages[-1].role == "user" else ())
    supplements = tuple(MessageDraft("supplement", f"supplement:{item.client_request_id}", item.text)
                        for item in trace.steering)
    replies = tuple(MessageDraft("question_reply", f"reply:{question.request_id}", question.answer)
                    for question in trace.questions if question.answer is not None)
    notice = _turn_notice(trace, waiting=waiting, deferred_closed=deferred_closed, progress=progress)
    return (*originals, *supplements, *replies, *progress, *((notice,) if notice is not None else ()))
