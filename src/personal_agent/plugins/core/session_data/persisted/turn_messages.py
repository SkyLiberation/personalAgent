"""Derived first-visible positions for messages, rebuilt from session commits."""

from dataclasses import dataclass

from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.observation.visible_messages import (
    MessageSlot,
    VisibleMessage,
    VisibleMessageSource,
    visible_message_drafts,
)
from personal_agent.kernel.contracts.scope import TurnId
from personal_agent.plugins.core.session_data.commits import (
    TurnChange,
)

from .events import SessionView


@dataclass(frozen=True, slots=True)
class IndexedMessage:
    source: VisibleMessageSource
    reference: MessageSlot

    def resolve(self, drafts: dict[str, MessageSlot], texts: dict[str, str]) -> VisibleMessage:
        slot = self.source.slot
        if self.reference != drafts.get(slot):
            raise ConversationOperationConflict("可见消息的来源或正文不一致")
        return VisibleMessage(kind=self.reference.kind, text=texts[slot], source=self.source)


def references(
    view: SessionView, turn_id: TurnId, through: int | None = None, *, slot: str | None = None
) -> tuple[IndexedMessage, ...]:
    return tuple(
        IndexedMessage(
            VisibleMessageSource(
                turn_id=turn_id, slot=msg.slot, seq=seq, ordinal=ordinal, item_no=item_no, revision=change.revision
            ),
            msg,
        )
        for seq, batch in enumerate(view.commits[:through], 1)
        for ordinal, change in enumerate(batch.items)
        if isinstance(change, TurnChange) and change.turn_id == turn_id
        for item_no, msg in enumerate(change.message_slots, 1)
        if slot is None or slot == msg.slot
    )


def committed_messages(
    view: SessionView, trace: InteractionTrace, *, through: int, waiting: bool, deferred_closed: bool
) -> tuple[VisibleMessage, ...]:
    drafts = visible_message_drafts(trace, waiting=waiting, deferred_closed=deferred_closed)
    if not drafts:
        return ()
    stored = references(view, trace.turn_id, through)
    active = {item.slot: item for item in drafts}
    if not active.keys() <= {item.source.slot for item in stored}:
        raise ConversationOperationConflict("缺少可见消息的首次提交位置")
    refs = {key: item.reference() for key, item in active.items()}
    texts = {key: item.text for key, item in active.items()}
    return tuple(item.resolve(refs, texts) for item in stored if item.source.slot in active)


def committed_message(
    indexed: IndexedMessage, trace: InteractionTrace, *, waiting: bool, deferred_closed: bool
) -> VisibleMessage:
    drafts = visible_message_drafts(trace, waiting=waiting, deferred_closed=deferred_closed)
    return indexed.resolve({item.slot: item.reference() for item in drafts}, {item.slot: item.text for item in drafts})
