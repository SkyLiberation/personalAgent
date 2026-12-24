"""Bind plan transitions and model reservations to the same session transaction."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from personal_agent.application.conversation.errors import (
    ConversationOperationConflict,
    ConversationOperationNotFound,
)
from personal_agent.application.conversation.models import (
    InteractionTrace,
    SessionId,
    StepModelBinding,
)
from personal_agent.application.conversation.plan_mode import (
    PlanModeCommand,
    PlanModeSelection,
    PlanReviewResolution,
    PlanReviewVote,
    direct_user_task,
)
from personal_agent.application.conversation.plan_transitions import (
    cancel_plan_turn,
    choose_plan_mode,
    initial_plan,
    plan_at_step,
    plan_selection_change,
    prior_plan_review,
    write_plan_review,
)
from personal_agent.capabilities.contracts.model import ModelSelection
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope
from personal_agent.plugins.llm.llm.session_model import (
    SavedSessionModel,
    SessionModelChange,
    SessionModelFacts,
    SessionModelUpdate,
    latest_model_dispatch,
)

from .commits import Scope, scope_key
from .storage import SessionFacts

if TYPE_CHECKING:
    from .transactions import SessionTransactions


def settle_plan_selection(tx: SessionFacts, scope: Scope,
                           selection: PlanModeSelection, trace: InteractionTrace, *, revision: int | None = None) -> None:
    tx.settle_plan(scope, selection)
    tx.session(scope).append(plan_selection_change(selection, trace, revision=revision))


def claim_plan_mode_at_step(trace: InteractionTrace, tx: SessionFacts) -> InteractionTrace:
    if not direct_user_task(trace) or trace.final_message is not None:
        return trace
    scope = scope_key(trace.principal, trace.session_id)
    selection = tx.queued_plan(scope)
    if selection is None or selection.target_turn_id != trace.turn_id:
        return trace
    selected, result = plan_at_step(trace, selection)
    settle_plan_selection(tx, scope, result, selected, revision=trace.revision + 1)
    return selected


def bind_initial_plan(trace: InteractionTrace, tx: SessionFacts) -> InteractionTrace:
    if not direct_user_task(trace):
        return trace
    scope = scope_key(trace.principal, trace.session_id)
    user_input = tx.followup(trace.principal, trace.session_id)
    if user_input is None or trace.turn_id != user_input.pending.turn_id:
        return trace
    pending = tx.queued_plan(scope)
    selected, applied = initial_plan(trace, pending, requested=user_input.plan_mode)
    if applied is not None:
        settle_plan_selection(tx, scope, applied, selected)
    return selected


class ModelSteps:
    def __init__(self, store: SessionTransactions) -> None:
        self._store = store

    def read_session_model(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SessionModelFacts:
        scope = scope_key(principal, session_id)
        with self._store.transaction(write=False) as tx:
            tx.require_session(principal, session_id)
            choice = tx.model(scope)
            history = []
            for trace in tx.newest_first(scope):
                history.append(trace)
                if latest_model_dispatch(trace) is not None:
                    break
            return SessionModelFacts(choice, tuple(history))

    def update_session_model(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                             request: SessionModelUpdate, check: Callable[[], None]) -> bool:
        scope = scope_key(principal, session_id)
        with self._store.transaction(write=True, scope=scope) as tx:
            tx.require_session(principal, session_id)
            current = tx.model(scope)
            if request.expected_revision != current.revision:
                return False
            check()
            if current.selection == request.selection:
                return True
            updated = SavedSessionModel(revision=current.revision + 1, selection=request.selection)
            tx.save_model(scope, updated)
            tx.session(scope).append(SessionModelChange(revision=updated.revision))
        return True

    def begin_main_step(self, scope: ExecutionScope, default: ModelSelection | None,
                        transport_identity: Callable[[ModelSelection], str] | None = None) -> InteractionTrace:
        with self._store.exclusive_run(scope.turn_id):
            with self._store.turn_transaction(scope.turn_id, write=True) as (turn, tx):
                trace = turn.trace
                if trace is None:
                    raise ConversationOperationNotFound("轮次不存在")
                if (trace.principal, trace.session_id) != (scope.principal, scope.session_id):
                    raise PermissionError("模型步骤不属于当前会话")
                if trace.preparing_model_step is not None or trace.pending_main_decision is not None:
                    return trace
                trace = claim_plan_mode_at_step(trace, tx)
                if trace.final_message is not None:
                    turn.trace = trace
                    return trace
                binding = StepModelBinding()
                if default is not None and not trace.session_id.startswith("child_"):
                    if transport_identity is None:
                        raise ValueError("session model steps require a transport identity reader")
                    selected = tx.model(scope_key(trace.principal, trace.session_id))
                    selection = selected.selection or default
                    binding = StepModelBinding(selection=selection, selection_revision=selected.revision,
                                               transport_id=transport_identity(selection))
                turn.trace = trace.reserve_main_step(binding)
            return turn.trace


class PlanSelections:
    def __init__(self, store: SessionTransactions) -> None:
        self._store = store

    def request_plan_mode(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                          command: PlanModeCommand) -> PlanModeSelection:
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")
        scope = scope_key(principal, session_id)
        with self._store.transaction(write=True, scope=scope) as tx:
            if (replayed := tx.replay_plan(scope, command)) is not None:
                return replayed
            tail = tx.tail(principal, session_id)
            change = choose_plan_mode(command, tail, tx.queued_plan(scope))
            if change.dropped is not None:
                tx.settle_plan(scope, change.dropped)
            if change.active is not None and change.active != tail:
                with self._store.turn_facts(change.active.turn_id, tx, write=True) as turn:
                    turn.trace = change.active
            tx.record_plan(scope, command, change.selection)
            tx.session(scope).append(plan_selection_change(change.selection, change.active))
            return change.selection

    def resolve_plan_review(self, scope: ExecutionScope, request_id: str, vote: PlanReviewVote, *,
                            channel_available: bool) -> PlanReviewResolution:
        if (prior := prior_plan_review(self._store.readonly.get(scope.turn_id), scope, request_id, vote)) is not None:
            return prior
        with self._store.turn_transaction(scope.turn_id, write=True) as (turn, tx):
            selection = tx.queued_plan(scope_key(scope.principal, scope.session_id))
            if selection is not None and selection.action == "cancel" and selection.target_turn_id == scope.turn_id:
                raise ConversationOperationConflict("本轮规划已有待生效的取消操作")
            return write_plan_review(turn, scope, request_id, vote, channel_available=channel_available)

    def ready_plan_mode_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]:
        with self._store.transaction(write=False) as tx:
            return tx.ready_plans()

    def has_queued_plan_mode(self, trace: InteractionTrace) -> bool:
        with self._store.transaction(write=False) as tx:
            selection = tx.queued_plan(scope_key(trace.principal, trace.session_id))
        return selection is not None and selection.target_turn_id == trace.turn_id

    def settle_queued_plan_cancellation(self, trace: InteractionTrace) -> bool:
        if not direct_user_task(trace) or trace.plan_mode is None or not trace.plan_mode.active:
            return False
        if not self.has_queued_plan_mode(trace):
            return False
        scope = scope_key(trace.principal, trace.session_id)
        with self._store.turn_transaction(trace.turn_id, write=True) as (turn, tx):
            active = turn.trace
            selection = tx.queued_plan(scope)
            if (selection is None or selection.action != "cancel" or selection.target_turn_id != trace.turn_id
                    or active is None or active.final_message is not None
                    or active.pending_main_decision is not None or active.preparing_model_step is not None):
                return False
            turn.trace = cancel_plan_turn(active)
            settle_plan_selection(tx, scope, selection.model_copy(update={"state": "cancelled"}), turn.trace)
            return True
