"""Derived first-visible positions for messages, rebuilt from session commits."""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.observation.session_observation import Change, TurnChange
from personal_agent.application.conversation.observation.visible_messages import (
    MessageSlot, VisibleMessage, VisibleMessageSource, visible_message_drafts,
)
from personal_agent.kernel.contracts.scope import TurnId

from .sqlite_session_inbox import scope_key


SCHEMA = """
CREATE TABLE IF NOT EXISTS session_turn_message (
    tenant_id TEXT NOT NULL, user_id TEXT NOT NULL, session_id TEXT NOT NULL,
    turn_id TEXT NOT NULL REFERENCES turn(id),
    slot TEXT NOT NULL, kind TEXT NOT NULL, digest TEXT NOT NULL,
    seq INTEGER NOT NULL, ordinal INTEGER NOT NULL, item_no INTEGER NOT NULL, revision INTEGER NOT NULL,
    PRIMARY KEY (tenant_id, user_id, session_id, turn_id, slot),
    FOREIGN KEY (tenant_id, user_id, session_id, seq)
        REFERENCES session_change(tenant_id, user_id, session_id, seq) ON DELETE CASCADE
) WITHOUT ROWID;
"""

_SCOPE = "tenant_id=? AND user_id=? AND session_id=?"
Scope = tuple[str, str, str]


@dataclass(frozen=True, slots=True)
class IndexedMessage:
    source: VisibleMessageSource
    reference: MessageSlot

    def resolve(self, drafts: dict[str, MessageSlot], texts: dict[str, str]) -> VisibleMessage:
        slot = self.source.slot
        if self.reference != drafts.get(slot):
            raise ConversationOperationConflict("可见消息的来源或正文不一致")
        return VisibleMessage(kind=self.reference.kind, text=texts[slot], source=self.source)


def index_commit(db: sqlite3.Connection, scope: Scope, seq: int, items: Sequence[Change]) -> None:
    db.executemany("INSERT INTO session_turn_message VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
        (*scope, item.turn_id, msg.slot, msg.kind, msg.digest, seq, ordinal, item_no, item.revision)
        for ordinal, item in enumerate(items) if isinstance(item, TurnChange)
        for item_no, msg in enumerate(item.message_slots, 1)
    ))


def references(db: sqlite3.Connection, scope: Scope, turn_id: TurnId, through: int | None = None,
               *, slot: str | None = None) -> tuple[IndexedMessage, ...]:
    filters = f"{_SCOPE} AND turn_id=?"
    params = (*scope, turn_id)
    if through is not None:
        filters += " AND seq<=?"
        params += (through,)
    if slot is not None:
        filters += " AND slot=?"
        params += (slot,)
    return tuple(
        IndexedMessage(VisibleMessageSource(turn_id=turn_id, slot=key, seq=seq, ordinal=ordinal,
                                           item_no=item_no, revision=revision),
                       MessageSlot(kind=kind, slot=key, digest=digest))
        for key, kind, digest, seq, ordinal, item_no, revision in db.execute(f"""
            SELECT slot, kind, digest, seq, ordinal, item_no, revision FROM session_turn_message
            WHERE {filters} ORDER BY seq, ordinal, item_no
        """, params)
    )


def committed_messages(db: sqlite3.Connection, trace: InteractionTrace, *, through: int,
                       waiting: bool, deferred_closed: bool) -> tuple[VisibleMessage, ...]:
    drafts = visible_message_drafts(trace, waiting=waiting, deferred_closed=deferred_closed)
    if not drafts:
        return ()
    stored = references(db, scope_key(trace.principal, trace.session_id), trace.turn_id, through)
    active = {item.slot: item for item in drafts}
    if not active.keys() <= {item.source.slot for item in stored}:
        raise ConversationOperationConflict("缺少可见消息的首次提交位置")
    refs = {key: item.reference() for key, item in active.items()}
    texts = {key: item.text for key, item in active.items()}
    return tuple(item.resolve(refs, texts) for item in stored if item.source.slot in active)


def committed_message(indexed: IndexedMessage, trace: InteractionTrace, *,
                      waiting: bool, deferred_closed: bool) -> VisibleMessage:
    drafts = visible_message_drafts(trace, waiting=waiting, deferred_closed=deferred_closed)
    return indexed.resolve({item.slot: item.reference() for item in drafts}, {item.slot: item.text for item in drafts})
