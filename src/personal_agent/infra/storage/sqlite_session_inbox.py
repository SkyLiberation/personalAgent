"""Durable user delivery facts sharing the Conversation revision transaction."""

import sqlite3

from pydantic import TypeAdapter

from personal_agent.application.conversation.errors import ConversationOperationNotFound
from personal_agent.application.conversation.models import ConversationMessage, DelegatedTurnSource, InteractionTrace, TurnSteeringRequest
from personal_agent.application.conversation.session_inbox import (
    FollowupInput, PendingWebTurn, SessionInput, SessionInputConflict, SessionInputReceipt, check_followup_claim, submitted_turn_id,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId, TurnId


SESSION_INBOX_SCHEMA = """
CREATE TABLE IF NOT EXISTS session_input (
    sequence INTEGER PRIMARY KEY,
    tenant_id TEXT NOT NULL, user_id TEXT NOT NULL, session_id TEXT NOT NULL,
    request_id TEXT NOT NULL, fingerprint TEXT NOT NULL, mode TEXT NOT NULL,
    target_turn_id TEXT, bound_turn_id TEXT REFERENCES turn(id), after_step INTEGER,
    state TEXT NOT NULL DEFAULT 'queued', reason TEXT,
    text TEXT, attachments TEXT, creates_session INTEGER NOT NULL, plan_mode INTEGER NOT NULL, agent_binding TEXT NOT NULL,
    UNIQUE(tenant_id, user_id, session_id, request_id),
    CHECK ((state='queued') = (text IS NOT NULL)),
    CHECK ((state='bound') = (bound_turn_id IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS session_input_fifo
    ON session_input(tenant_id, user_id, session_id, mode, state, sequence);
CREATE INDEX IF NOT EXISTS session_input_target ON session_input(target_turn_id, state, sequence);
CREATE INDEX IF NOT EXISTS session_input_bound ON session_input(bound_turn_id);
"""

_SCOPE = "tenant_id=? AND user_id=? AND session_id=?"
_COLUMNS = ("sequence, request_id, mode, state, target_turn_id, bound_turn_id, after_step, "
            "reason, text, attachments, creates_session, fingerprint, plan_mode, agent_binding")
_ATTACHMENTS = TypeAdapter(tuple[ResourceRef, ...])


def scope_key(principal: AuthenticatedPrincipal, session_id: SessionId) -> tuple[str, str, str]:
    return principal.tenant_id, principal.user_id, session_id


def read(db: sqlite3.Connection, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str):
    return db.execute(f"SELECT {_COLUMNS} FROM session_input WHERE {_SCOPE} AND request_id=?",
                      (*scope_key(principal, session_id), request_id)).fetchone()


def check_replay(row, item: SessionInput) -> None:
    if row is not None and row[11] != canonical_digest(item):
        raise SessionInputConflict("request_conflict")


def receipt(row, session_id: SessionId, *, trace: InteractionTrace | None = None,
            blocker: InteractionTrace | None = None, reason: str | None = None) -> SessionInputReceipt:
    seq, key, mode, state, target, bound, step, recorded_reason, original, attachments, _, _, _, _ = row
    refs = ()
    if state == "queued" and mode == "followup":
        refs = _ATTACHMENTS.validate_json(attachments)
    if trace is not None and state == "bound":
        if mode == "followup":
            original, refs = trace.messages[-1].content, trace.input_artifact_refs
        else:
            original = next(item.text for item in trace.steering if item.client_request_id == key)
    return SessionInputReceipt(sequence=seq, client_request_id=key, session_id=session_id, mode=mode, state=state,
        target_turn_id=target, bound_turn_id=bound, after_step=step, text=original, input_artifact_refs=refs,
        reason=recorded_reason or reason, blocked_by_turn_id=blocker.turn_id if blocker is not None else None)


def enqueue(db: sqlite3.Connection, principal: AuthenticatedPrincipal, session_id: SessionId, item: SessionInput,
            binding: AgentPreset):
    follow = isinstance(item, FollowupInput)
    refs = _ATTACHMENTS.dump_json(item.input_artifact_refs).decode() if follow else None
    db.execute("""INSERT INTO session_input
        (tenant_id,user_id,session_id,request_id,fingerprint,mode,target_turn_id,text,attachments,creates_session,plan_mode,agent_binding)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (*scope_key(principal, session_id), item.client_request_id, canonical_digest(item), item.mode,
         None if follow else item.target_turn_id, item.text, refs, follow and item.create_session, follow and item.plan_mode,
         binding.model_dump_json()))
    return read(db, principal, session_id, item.client_request_id)


def rows(db: sqlite3.Connection, principal: AuthenticatedPrincipal, session_id: SessionId, after: int, limit: int):
    return db.execute(f"""SELECT {_COLUMNS} FROM session_input WHERE {_SCOPE} AND sequence>?
                          ORDER BY sequence LIMIT ?""", (*scope_key(principal, session_id), after, limit)).fetchall()

def queued_rows(db: sqlite3.Connection, principal: AuthenticatedPrincipal, session_id: SessionId):
    return db.execute(f"""SELECT {_COLUMNS} FROM session_input WHERE {_SCOPE} AND state='queued'
                          ORDER BY sequence""", scope_key(principal, session_id)).fetchall()


def reserved(db: sqlite3.Connection, principal: AuthenticatedPrincipal, session_id: SessionId) -> bool:
    return db.execute(f"""SELECT 1 FROM session_input
        WHERE {_SCOPE} AND creates_session=1 AND state='queued'""", scope_key(principal, session_id)).fetchone() is not None


def head(db: sqlite3.Connection, principal: AuthenticatedPrincipal, session_id: SessionId):
    return db.execute(f"""SELECT {_COLUMNS} FROM session_input WHERE {_SCOPE} AND mode='followup' AND state='queued'
                          ORDER BY sequence LIMIT 1""", scope_key(principal, session_id)).fetchone()


def requests_plan_mode(row) -> bool:
    return bool(row[12])


def agent_binding(row) -> AgentPreset:
    return AgentPreset.model_validate_json(row[13])


def pending(row, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: TurnId) -> PendingWebTurn:
    return PendingWebTurn(turn_id=turn_id, principal=principal, session_id=session_id,
        client_request_id=row[1], message=ConversationMessage(role="user", content=row[8]),
        agent_binding=agent_binding(row),
        create_session=bool(row[10]), input_artifact_refs=_ATTACHMENTS.validate_json(row[9]))


def steers(db: sqlite3.Connection, turn_id: TurnId) -> tuple[TurnSteeringRequest, ...]:
    return tuple(TurnSteeringRequest(client_request_id=key, text=text) for key, text in db.execute(
        """SELECT request_id,text FROM session_input WHERE target_turn_id=? AND state='queued' ORDER BY sequence""",
        (turn_id,)))


def finish_steers(db: sqlite3.Connection, trace: InteractionTrace, previous: InteractionTrace | None):
    prior = len(previous.steering) if previous is not None else 0
    changed = []
    for item in trace.steering[prior:]:
        changed.extend(db.execute(f"""UPDATE session_input SET state='bound',bound_turn_id=?,after_step=?,text=NULL
            WHERE {_SCOPE} AND request_id=? AND state='queued' RETURNING {_COLUMNS}""",
            (trace.turn_id, item.after_step, *scope_key(trace.principal, trace.session_id), item.client_request_id)))
    if trace.final_message is not None:
        changed.extend(sorted(db.execute(f"""UPDATE session_input SET state='undelivered',reason='target_closed',text=NULL
                      WHERE target_turn_id=? AND state='queued' RETURNING {_COLUMNS}""", (trace.turn_id,))))
    return changed


def withdraw(db: sqlite3.Connection, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str):
    row = read(db, principal, session_id, request_id)
    if row is None:
        raise ConversationOperationNotFound("输入不存在")
    if row[3] in {"bound", "undelivered"}:
        raise SessionInputConflict("already_bound" if row[3] == "bound" else "undelivered", row[5] or row[4])
    if row[3] == "queued":
        db.execute("""UPDATE session_input SET state='withdrawn',text=NULL,attachments=NULL WHERE sequence=?""", (row[0],))
    return read(db, principal, session_id, request_id)


def reject(db: sqlite3.Connection, principal: AuthenticatedPrincipal, session_id: SessionId,
           request_id: str, reason: str):
    return db.execute(f"""UPDATE session_input SET state='undelivered',reason=?,text=NULL,attachments=NULL
                  WHERE {_SCOPE} AND request_id=? AND state='queued' RETURNING {_COLUMNS}""",
               (reason, *scope_key(principal, session_id), request_id)).fetchone()


def waiting_sessions(db: sqlite3.Connection) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]:
    rows = db.execute("""SELECT tenant_id,user_id,session_id FROM (
        SELECT tenant_id,user_id,session_id,sequence FROM session_input WHERE state='queued'
        UNION ALL
        SELECT i.tenant_id,i.user_id,i.session_id,i.sequence FROM session_input i
        JOIN revision r ON i.bound_turn_id=r.turn_id
        WHERE i.mode='followup' AND i.state='bound'
          AND r.number=(SELECT MAX(v.number) FROM revision v WHERE v.turn_id=r.turn_id)
          AND NOT EXISTS (SELECT 1 FROM revision f WHERE f.turn_id=r.turn_id
              AND json_type(f.facts,'$.final_message')='object')
    ) GROUP BY tenant_id,user_id,session_id ORDER BY MIN(sequence)""")
    return tuple((AuthenticatedPrincipal(tenant_id=tenant, user_id=user), session) for tenant, user, session in rows)


def bound(db: sqlite3.Connection, turn_id: TurnId) -> bool:
    return db.execute("""SELECT 1 FROM session_input WHERE bound_turn_id=? AND mode='followup'""",
                      (turn_id,)).fetchone() is not None


def claim(db: sqlite3.Connection, trace: InteractionTrace) -> int | None:
    if isinstance(trace.input_source, DelegatedTurnSource):
        return None
    first = head(db, trace.principal, trace.session_id)
    if first is None:
        check_followup_claim(trace, None)
        return None
    turn_id = submitted_turn_id(trace.principal, trace.session_id, first[1])
    check_followup_claim(trace, pending(first, trace.principal, trace.session_id, turn_id))
    return first[0]


def bind(db: sqlite3.Connection, sequence: int, turn_id: TurnId):
    return db.execute(f"""UPDATE session_input SET state='bound',bound_turn_id=?,text=NULL,attachments=NULL
                         WHERE sequence=? RETURNING {_COLUMNS}""", (turn_id, sequence)).fetchone()
