"""Atomic input delivery, replay and step-boundary checks."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from typing import TYPE_CHECKING

from personal_agent.application.conversation.deferred_results import result_owner
from personal_agent.application.conversation.errors import (
    ConversationOperationConflict,
    ConversationOperationNotFound,
)
from personal_agent.application.conversation.injected_context import (
    TEAM_PRODUCER,
    ContextDelivery,
    InjectedContext,
    eligible,
)
from personal_agent.application.conversation.models import InteractionTrace, SessionId, TurnSteeringRequest
from personal_agent.application.conversation.session_inbox import (
    FollowupInput,
    SessionInput,
    SessionInputConflict,
    SessionInputReceipt,
    input_blocker,
)
from personal_agent.plugins.core.session_data.operations import ensure_steering_open
from personal_agent.application.conversation.team_messaging import TeamMessage
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, TurnId
from personal_agent.kernel.contracts.tool import AgentPreset

from . import sqlite_context_inbox, sqlite_session_inbox
from . import sqlite_session_observation as observation
from .sqlite_session_reader import TAIL

if TYPE_CHECKING:
    from .sqlite_conversation_journal import SqliteSessionPersistence


class SqliteSessionInputs:
    def __init__(self, store: SqliteSessionPersistence) -> None:
        self._store = store

    def inject_context(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                       fact: InjectedContext, *, goal_session_exists: bool = False) -> ContextDelivery:
        with closing(self._store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            scope = sqlite_session_inbox.scope_key(principal, session_id)
            if fact.target_turn_id is not None:
                trace = self._store.readonly.latest(db, fact.target_turn_id)
                if trace is None or (trace.principal, trace.session_id) != (principal, session_id):
                    raise ConversationOperationNotFound("轮次不存在")
                closed = not eligible(trace, fact.target_turn_id)
            else:
                if (not goal_session_exists and db.execute(TAIL, scope).fetchone() is None
                        and not sqlite_session_inbox.reserved(db, principal, session_id)):
                    raise ConversationOperationNotFound("会话不存在")
                closed = False
            return sqlite_context_inbox.submit(db, scope, fact, closed=closed)

    @contextmanager
    def watch_step_input(self, scope: ExecutionScope, hint: Callable[[], None]) -> Iterator[Callable[[], bool]]:
        """Subscribe before the initial read, using the same pending facts as model registration."""
        turn_id, session_id = scope.turn_id, scope.session_id
        if turn_id is None or session_id is None:
            raise PermissionError("等待输入需要当前会话轮次")

        def pending() -> bool:
            with self._store.turn_transaction(turn_id, write=False) as (turn, tx):
                trace = turn.trace
                if (trace is None or trace.final_message is not None
                        or (trace.principal, trace.session_id) != (scope.principal, session_id)):
                    raise PermissionError("等待输入的会话轮次不可用")
                return bool(sqlite_context_inbox.team_pending(tx.db, turn_id)
                            or sqlite_session_inbox.steers(tx.db, turn_id)
                            or turn.pending_step(result_owner(trace)))

        with self._store.observation.subscribe(scope.principal, session_id, hint):
            yield pending

    def queue_team_message(self, message: TeamMessage) -> TurnId | None:
        parent = message.sender.root
        with self._store.turn_transaction(parent.turn_id, write=True) as (turn, tx):
            trace = turn.require_turn(parent)
            if trace.final_message is not None or parent in turn.state.closed_parents:
                raise PermissionError("团队所属任务已结束")

            def finished(ref: TurnId) -> bool:
                child = self._store.readonly.latest(tx.db, ref)
                return child is not None and child.final_message is not None

            target = sqlite_context_inbox.prior_target(tx.db, message) or message.target(turn.state, finished)
            if target is None:
                return None
            fact = InjectedContext(producer=TEAM_PRODUCER, event_id=message.event_id,
                                   target_turn_id=target, text=message.text)
            scope = sqlite_session_inbox.scope_key(parent.principal, message.recipient)
            sqlite_context_inbox.submit(tx.db, scope, fact, closed=False)
        self._store.observation.notify(scope)
        return target

    def has_pending_team_message(self, turn_id: TurnId) -> bool:
        with self._store.readonly.snapshot() as db:
            return sqlite_context_inbox.team_pending(db, turn_id)

    def pending_context(self, trace: InteractionTrace) -> tuple[InjectedContext, ...]:
        with self._store.readonly.snapshot() as db:
            return sqlite_context_inbox.pending(db, trace)

    def submit_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, item: SessionInput,
                             *, binding: AgentPreset, goal_session_exists: bool = False) -> SessionInputReceipt:
        scope = sqlite_session_inbox.scope_key(principal, session_id)
        with self._store.observation.transaction(write=True) as tx:
            db = tx.db
            existing = sqlite_session_inbox.read(db, principal, session_id, item.client_request_id)
            tail_row = db.execute(TAIL, scope).fetchone()
            if existing is not None:
                sqlite_session_inbox.check_replay(existing, item)
                return self._store.readonly.input_receipt(db, principal, session_id, existing, tail_row)
            exists = tail_row is not None or goal_session_exists
            reserved = sqlite_session_inbox.reserved(db, principal, session_id)
            if isinstance(item, FollowupInput):
                if item.create_session and (exists or reserved):
                    raise SessionInputConflict("session_exists")
                if not item.create_session and not (exists or reserved):
                    raise ConversationOperationNotFound("会话不存在")
            else:
                trace = self._store.readonly.latest(db, item.target_turn_id)
                if trace is None or (trace.principal, trace.session_id) != (principal, session_id):
                    raise ConversationOperationNotFound("轮次不存在")
                if tail_row is None or tail_row[0] != item.target_turn_id:
                    raise SessionInputConflict("target_closed", item.target_turn_id)
                state = self._store.readonly.deferred_state(db, item.target_turn_id)
                ensure_steering_open(trace, state)
            if tail_row is not None:
                recorded = self._store.readonly.latest(db, tail_row[0]).agent_binding
            else:
                first = sqlite_session_inbox.head(db, principal, session_id)
                recorded = sqlite_session_inbox.agent_binding(first) if first is not None else None
            if recorded is not None and recorded != binding:
                raise ConversationOperationConflict("会话预设已变化")
            row = sqlite_session_inbox.enqueue(db, principal, session_id, item, binding)
            tx.session(scope).append(observation.input_change(row))
            return self._store.readonly.input_receipt(db, principal, session_id, row, tail_row)

    def withdraw_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                               request_id: str) -> SessionInputReceipt:
        with self._store.observation.transaction(write=True) as tx:
            db = tx.db
            before = sqlite_session_inbox.read(db, principal, session_id, request_id)
            row = sqlite_session_inbox.withdraw(db, principal, session_id, request_id)
            if before[3] != row[3]:
                tx.session(sqlite_session_inbox.scope_key(principal, session_id)).append(observation.input_change(row))
            return sqlite_session_inbox.receipt(row, session_id)

    def reject_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                             request_id: str, reason: str) -> None:
        with self._store.observation.transaction(write=True) as tx:
            row = sqlite_session_inbox.reject(tx.db, principal, session_id, request_id, reason)
            if row is not None:
                tx.session(sqlite_session_inbox.scope_key(principal, session_id)).append(observation.input_change(row))

    def pending_followup_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]:
        with self._store.readonly.snapshot() as db:
            ready = []
            for principal, session_id in sqlite_session_inbox.waiting_sessions(db):
                row = db.execute(TAIL, sqlite_session_inbox.scope_key(principal, session_id)).fetchone()
                tail = self._store.readonly.latest(db, row[0]) if row is not None else None
                if tail is None:
                    ready.append((principal, session_id))
                    continue
                reason = input_blocker(tail, self._store.readonly.deferred_state(db, tail.turn_id))
                if reason in {None, "running"} or (reason == "waiting_results" and sqlite_session_inbox.steers(db, tail.turn_id)):
                    ready.append((principal, session_id))
            return tuple(ready)

    def is_bound_followup(self, turn_id: TurnId) -> bool:
        with self._store.readonly.snapshot() as db:
            return sqlite_session_inbox.bound(db, turn_id)

    def pending_steering(self, run_ref: str) -> tuple[TurnSteeringRequest, ...]:
        with self._store.readonly.snapshot() as db:
            return sqlite_session_inbox.steers(db, run_ref)
