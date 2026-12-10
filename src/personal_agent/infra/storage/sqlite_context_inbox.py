"""Passive inputs share the model-request registration transaction."""

import sqlite3

from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.injected_context import (
    TEAM_PRODUCER, ContextDelivery, InjectedContext, eligible, new_step_facts,
)
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.team_messaging import TeamMessage
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import TurnId


SCHEMA = f"""
CREATE TABLE IF NOT EXISTS conversation_injection (
    sequence INTEGER PRIMARY KEY,
    tenant_id TEXT NOT NULL, user_id TEXT NOT NULL, session_id TEXT NOT NULL,
    producer TEXT NOT NULL, event_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
    target_turn_id TEXT, text TEXT, outcome TEXT NOT NULL, reason TEXT,
    turn_id TEXT REFERENCES turn(id), step_no INTEGER,
    UNIQUE(tenant_id,user_id,session_id,producer,event_id)
);
CREATE INDEX IF NOT EXISTS context_inbox_pending
ON conversation_injection(tenant_id,user_id,session_id,outcome,sequence);
CREATE INDEX IF NOT EXISTS context_inbox_target ON conversation_injection(target_turn_id,producer,outcome);
CREATE UNIQUE INDEX IF NOT EXISTS team_event ON conversation_injection(producer,event_id) WHERE producer='{TEAM_PRODUCER}';
"""

_KEY = "tenant_id=? AND user_id=? AND session_id=? AND producer=? AND event_id=?"


def submit(db: sqlite3.Connection, scope: tuple[str, str, str], fact: InjectedContext, *, closed: bool) -> ContextDelivery:
    key = (*scope, fact.producer, fact.event_id)
    digest = canonical_digest(fact)
    row = db.execute(
        f"SELECT fingerprint,outcome,turn_id,step_no,reason FROM conversation_injection WHERE {_KEY}", key,
    ).fetchone()
    if row is None:
        outcome, reason = ("undelivered", "target_closed") if closed else ("queued", None)
        db.execute("""INSERT INTO conversation_injection
            (tenant_id,user_id,session_id,producer,event_id,fingerprint,target_turn_id,text,outcome,reason)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (*key, digest, fact.target_turn_id, None if closed else fact.text, outcome, reason))
        row = (digest, outcome, None, None, reason)
    if row[0] != digest:
        raise ConversationOperationConflict("插件事件标识已绑定不同内容或范围")
    return ContextDelivery(producer=fact.producer, event_id=fact.event_id, outcome=row[1],
                           turn_id=row[2], step_no=row[3], reason=row[4])


def team_pending(db: sqlite3.Connection, turn_id: TurnId) -> bool:
    return db.execute("""SELECT 1 FROM conversation_injection
        WHERE target_turn_id=? AND producer=? AND outcome='queued' LIMIT 1""",
        (turn_id, TEAM_PRODUCER)).fetchone() is not None


def prior_target(db: sqlite3.Connection, message: TeamMessage) -> TurnId | None:
    row = db.execute("""SELECT session_id,target_turn_id FROM conversation_injection
                        WHERE producer=? AND event_id=?""", (TEAM_PRODUCER, message.event_id)).fetchone()
    if row and row[0] != message.recipient:
        raise ConversationOperationConflict("团队消息标识已绑定其他收件人")
    return row[1] if row else None


def pending(db: sqlite3.Connection, trace: InteractionTrace) -> tuple[InjectedContext, ...]:
    if trace.final_message is not None:
        return ()
    include_session = eligible(trace, None)
    rows = db.execute("""SELECT producer,event_id,target_turn_id,text FROM conversation_injection
             WHERE tenant_id=? AND user_id=? AND session_id=? AND outcome='queued'
               AND (producer=? OR ?) AND (target_turn_id=? OR (target_turn_id IS NULL AND ?))
             ORDER BY sequence LIMIT 16""",
        (trace.principal.tenant_id, trace.principal.user_id, trace.session_id, TEAM_PRODUCER,
         eligible(trace, trace.turn_id), trace.turn_id, include_session))
    return tuple(InjectedContext(producer=producer, event_id=event, target_turn_id=target, text=text)
                 for producer, event, target, text in rows)


def commit(db: sqlite3.Connection, trace: InteractionTrace, previous: InteractionTrace | None) -> None:
    step, facts = new_step_facts(trace, previous)
    for fact in facts:
        key = (trace.principal.tenant_id, trace.principal.user_id, trace.session_id, fact.producer, fact.event_id)
        if not db.execute(
            f"""UPDATE conversation_injection SET outcome='bound',turn_id=?,step_no=?,text=NULL
                WHERE {_KEY} AND fingerprint=? AND outcome='queued'""",
            (trace.turn_id, step, *key, canonical_digest(fact)),
        ).rowcount:
            raise ConversationOperationConflict("插件事实已接入或超出当前轮次范围")
    if trace.final_message is not None:
        db.execute("""UPDATE conversation_injection SET outcome='undelivered',reason='target_closed',text=NULL
                      WHERE target_turn_id=? AND outcome='queued'""", (trace.turn_id,))
