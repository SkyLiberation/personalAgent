"""Atomic input delivery, replay and step-boundary checks."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager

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
from personal_agent.application.conversation.models import (
    InteractionTrace,
    SessionId,
    TurnSteeringRequest,
)
from personal_agent.application.conversation.session_inbox import (
    FollowupInput,
    SessionInput,
    SessionInputConflict,
    SessionInputReceipt,
    input_blocker,
)
from personal_agent.application.conversation.team_messaging import TeamMessage
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
    TurnId,
)
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.plugins.core.session_data.operations import ensure_steering_open

from personal_agent.kernel.contracts.derivation import canonical_digest

from .commits import scope_key
from .storage import SessionSignals
from .transactions import SessionTransactions


class InputDelivery:
    def __init__(self, store: SessionTransactions, signals: SessionSignals) -> None:
        self._store = store
        self._signals = signals

    def inject_context(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                       fact: InjectedContext) -> ContextDelivery:
        scope = scope_key(principal, session_id)
        with self._store.transaction(write=True, scope=scope) as tx:
            if fact.target_turn_id is not None:
                trace = tx.latest(fact.target_turn_id)
                if trace is None or (trace.principal, trace.session_id) != (principal, session_id):
                    raise ConversationOperationNotFound("轮次不存在")
                closed = not eligible(trace, fact.target_turn_id)
            else:
                tx.require_session(principal, session_id)
                closed = False
            return tx.submit_context(scope, fact, closed=closed)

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
                return bool(tx.team_pending(turn_id)
                            or tx.steers(turn_id)
                            or turn.pending_step(result_owner(trace)))

        with self._signals.subscribe(scope.principal, session_id, hint):
            yield pending

    def queue_team_message(self, message: TeamMessage) -> TurnId | None:
        parent = message.sender.root
        scope = scope_key(parent.principal, message.recipient)
        guards = (canonical_digest(scope_key(parent.principal, parent.session_id)),
                  canonical_digest(("team", message.event_id)))
        with (self._store.transaction(write=True, scope=scope, guards=guards) as tx,
              self._store.turn_facts(parent.turn_id, tx, write=False) as turn):
            trace = turn.require_turn(parent)
            if trace.final_message is not None or parent in turn.state.closed_parents:
                raise PermissionError("团队所属任务已结束")

            def finished(ref: TurnId) -> bool:
                child = tx.latest(ref)
                return child is not None and child.final_message is not None

            target = tx.prior_target(message) or message.target(turn.state, finished)
            if target is None:
                return None
            fact = InjectedContext(producer=TEAM_PRODUCER, event_id=message.event_id,
                                   target_turn_id=target, text=message.text)
            tx.submit_context(scope, fact, closed=False)
        self._signals.notify(scope)
        return target

    def has_pending_team_message(self, turn_id: TurnId) -> bool:
        with self._store.transaction(write=False) as tx:
            return tx.team_pending(turn_id)

    def pending_context(self, trace: InteractionTrace) -> tuple[InjectedContext, ...]:
        with self._store.transaction(write=False) as tx:
            if trace.final_message is not None:
                return ()
            return tx.pending_context(trace, targeted=eligible(trace, trace.turn_id), general=eligible(trace, None))

    def submit_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, item: SessionInput,
                             *, binding: AgentPreset) -> SessionInputReceipt:
        scope = scope_key(principal, session_id)
        with self._store.transaction(write=True, scope=scope) as tx:
            existing = tx.receipt(principal, session_id, item.client_request_id, replay=item)
            if existing is not None:
                return existing
            tail = tx.tail(principal, session_id)
            header = tx.header(principal, session_id)
            if header is None:
                raise ConversationOperationNotFound("会话不存在")
            if header.agent_preset != binding:
                raise ConversationOperationConflict("会话预设已变化")
            if not isinstance(item, FollowupInput):
                trace = tx.latest(item.target_turn_id)
                if trace is None or (trace.principal, trace.session_id) != (principal, session_id):
                    raise ConversationOperationNotFound("轮次不存在")
                if tail is None or tail.turn_id != item.target_turn_id:
                    raise SessionInputConflict("target_closed", item.target_turn_id)
                state = tx.deferred_state(item.target_turn_id)
                ensure_steering_open(trace, state)
            change, receipt = tx.enqueue(principal, session_id, item, binding)
            tx.session(scope).append(change)
            return receipt

    def withdraw_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                               request_id: str) -> SessionInputReceipt:
        with self._store.transaction(write=True, scope=scope_key(principal, session_id)) as tx:
            before = tx.receipt(principal, session_id, request_id)
            if before is None:
                raise ConversationOperationNotFound("输入不存在")
            if before.state in {"bound", "undelivered"}:
                raise SessionInputConflict("already_bound" if before.state == "bound" else "undelivered",
                                           before.bound_turn_id or before.target_turn_id)
            if before.state == "withdrawn":
                return before
            change, receipt = tx.withdraw(before.sequence, session_id)
            tx.session(scope_key(principal, session_id)).append(change)
            return receipt

    def reject_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                             request_id: str, reason: str) -> None:
        with self._store.transaction(write=True, scope=scope_key(principal, session_id)) as tx:
            change = tx.reject(principal, session_id, request_id, reason)
            if change is not None:
                tx.session(scope_key(principal, session_id)).append(change)

    def pending_followup_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]:
        with self._store.transaction(write=False) as tx:
            ready = []
            for principal, session_id in tx.waiting_sessions():
                tail = tx.tail(principal, session_id)
                if tail is None:
                    ready.append((principal, session_id))
                    continue
                reason = input_blocker(tail, tx.deferred_state(tail.turn_id))
                if reason in {None, "running"} or (reason == "waiting_results" and tx.steers(tail.turn_id)):
                    ready.append((principal, session_id))
            return tuple(ready)

    def is_bound_followup(self, turn_id: TurnId) -> bool:
        with self._store.transaction(write=False) as tx:
            return tx.bound(turn_id)

    def pending_steering(self, run_ref: str) -> tuple[TurnSteeringRequest, ...]:
        with self._store.transaction(write=False) as tx:
            return tx.steers(run_ref)
