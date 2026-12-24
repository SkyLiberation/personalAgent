"""Apply turn rules and derive ordered changes in the same snapshot as the durable facts."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from itertools import chain

from personal_agent.application.conversation.deferred_results import DeferredTurnState
from personal_agent.application.conversation.errors import (
    ConversationDeferredPending,
    ConversationOperationConflict,
    ConversationOperationNotFound,
    ConversationTurnBlocked,
)
from personal_agent.application.conversation.injected_context import new_step_facts
from personal_agent.application.conversation.models import (
    ActionObservation,
    DelegatedTurnSource,
    InteractionTrace,
)
from personal_agent.application.conversation.observation.activity import (
    TurnActivityFacts,
)
from personal_agent.application.conversation.observation.turn_updates import (
    deferred_changes,
    turn_updates,
)
from personal_agent.application.conversation.session_inbox import (
    check_followup_claim,
    input_blocker,
)
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    SessionId,
    TurnId,
)

from .commits import Change, Scope, SessionAppend, scope_key
from .deferred_journal import DeferredTurnTransaction
from .journal import model_work_ready_at, validate_revision, validate_turn_ref
from .operations import check_steering_commit
from .steps import bind_initial_plan, settle_plan_selection
from .storage import InteractionKind, SessionFacts, SessionStorage


def _interaction_kind(turn: InteractionTrace | None) -> InteractionKind | None:
    if turn is None:
        return None
    if turn.pending_question is not None:
        return "question"
    if turn.pending_plan_review is not None:
        return "plan-review"
    if turn.pending_workspace_approval is not None:
        return "workspace-approval"
    return "approval" if turn.pending_mcp_approval is not None else None


def _admit_goal_round(tx: SessionFacts, trace: InteractionTrace) -> None:
    principal, session_id = trace.principal, trace.session_id
    source, job_origin = trace.goal_round, trace.goal_job_origin
    goal_tx = tx.goal(principal, session_id)
    goal = goal_tx.current()
    if (not goal or goal.phase != "active" or goal.rounds_started >= goal.max_goal_rounds
            or source != goal.round_source(goal.rounds_started + 1)):
        raise ConversationOperationConflict("当前 Goal 的目标、修订或轮号已经变化")
    definition = goal_tx.definition_turn(goal.id)
    if job_origin is not None and (job_origin.turn_id != definition or not goal_tx.direct_user_turn(job_origin.turn_id)
            or (job_origin.principal, job_origin.session_id) != (principal, session_id)):
        raise ConversationOperationConflict("Goal 作业来源与当前目标的定义轮不一致")
    tx.session(scope_key(principal, session_id)).append(tx.insert_goal_round(trace))


def _admit_turn(tx: SessionFacts, trace: InteractionTrace, session: SessionAppend) -> None:
    queued = None
    if not isinstance(trace.input_source, DelegatedTurnSource):
        queued = tx.followup(trace.principal, trace.session_id)
        check_followup_claim(trace, queued.pending if queued else None)
        header = tx.header(trace.principal, trace.session_id)
        if header is None or header.agent_preset != trace.agent_binding:
            raise ConversationOperationConflict("主会话身份或预设与轮次不一致")
    predecessor = tx.tail(trace.principal, trace.session_id)
    input_role = "system" if trace.goal_round is not None or trace.job_result is not None else "user"
    if (not trace.messages or trace.messages[-1].role != input_role
            or (trace.goal_round is not None and trace.source_platform != "web")):
        raise ConversationOperationConflict("轮次输入与登记的来源不符")
    if queued and predecessor and input_blocker(predecessor, tx.deferred_state(predecessor.turn_id)) is not None:
        raise ConversationTurnBlocked(predecessor.turn_id)
    if predecessor is None:
        if len(trace.messages) != 1:
            raise ConversationOperationConflict("新会话只能提交本次用户输入")
    elif (len(trace.messages) != len(predecessor.messages) + 2
            or trace.messages[-2].role != "assistant" or trace.messages[:-2] != predecessor.messages):
        raise ConversationOperationConflict("已提交的会话前驱变化，请重新提交")
    if queued is not None:
        session.append(tx.bind(queued.sequence, trace.turn_id))
    if trace.goal_round is not None:
        _admit_goal_round(tx, trace)


def _changes(tx: SessionFacts, trace: InteractionTrace, previous: InteractionTrace | None, *,
             state: DeferredTurnState | None, prior_state: DeferredTurnState | None) -> tuple[Change, ...]:
    return turn_updates(trace, previous, state=state, prior_state=prior_state,
                        load_number=lambda: tx.number(trace.turn_id), load_published_slots=lambda: tx.published(trace))


class SessionTransactions:
    """Run the same admission, settlement and recovery logic for every backend."""

    def __init__(self, storage: SessionStorage) -> None:
        self.transaction = storage.transaction
        self.readonly = storage.readonly
        self.subscriptions = storage.subscriptions
        self.exclusive_run = storage.exclusive_run
        self.open_writer = storage.open_writer
        self.ready_model_retry_sessions = storage.ready_model_retry_sessions
        self.waiting_interaction_sessions = storage.waiting_interaction_sessions

    def _goal_job_source(self, tx: SessionFacts, trace: InteractionTrace | None) -> DeferredTurnTransaction | None:
        if trace is None or trace.goal_job_origin is None:
            return None
        turn_id = trace.goal_job_origin.turn_id
        source = tx.latest(turn_id)
        if source is None:
            raise ConversationOperationConflict("Goal 的作业来源不存在")
        return DeferredTurnTransaction(source, tx.deferred_state(turn_id) or DeferredTurnState(),
                                       result_turn_open=tx.is_result_turn_open)

    def _refresh_goal_readiness(self, tx: SessionFacts, source: InteractionTrace, now: datetime) -> None:
        trace = tx.tail(source.principal, source.session_id)
        if (trace is None or trace.turn_id == source.turn_id or trace.final_message is not None or trace.goal_job_origin is None
                or trace.goal_job_origin.turn_id != source.turn_id):
            return
        saved = tx.deferred_state(trace.turn_id)
        turn = DeferredTurnTransaction(trace, saved or DeferredTurnState(), goal_source=self._goal_job_source(tx, trace))
        ready_at = turn.ready_at(now)
        if saved is not None or ready_at is not None:
            tx.save_deferred(trace.turn_id, turn.state, ready_at)

    @contextmanager
    def turn(self, turn_id: TurnId, *, write: bool = False, scope: Scope | None = None,
             guards: tuple[str, ...] = ()) -> Iterator[DeferredTurnTransaction]:
        with self.turn_transaction(turn_id, write=write, scope=scope, guards=guards) as (turn, _):
            yield turn

    @contextmanager
    def turn_transaction(self, turn_id: TurnId, *, write: bool, scope: Scope | None = None,
                         guards: tuple[str, ...] = ()) -> Iterator[tuple[DeferredTurnTransaction, SessionFacts]]:
        if write and scope is None:
            current = self.readonly.get(turn_id)
            if current is None:
                raise ConversationOperationNotFound("轮次不存在")
            scope = scope_key(current.principal, current.session_id)
        with self.transaction(write=write, scope=scope, guards=guards) as tx:
            with self.turn_facts(turn_id, tx, write=write) as turn:
                yield turn, tx

    @contextmanager
    def turn_facts(
        self, turn_id: TurnId, tx: SessionFacts, *, write: bool,
    ) -> Iterator[DeferredTurnTransaction]:
        validate_turn_ref(turn_id)
        previous = tx.latest(turn_id)
        origin_id = previous.job_result.origin.turn_id if previous is not None and previous.job_result else turn_id
        origin = tx.latest(origin_id) if origin_id != turn_id else None
        saved = tx.deferred_state(origin_id)
        state = saved if saved is not None else DeferredTurnState()
        source = self._goal_job_source(tx, previous)
        source_state = source.state if source is not None else None
        turn = DeferredTurnTransaction(previous, state, origin=origin, result_turn_open=tx.is_result_turn_open,
            workspace_writer=lambda path: self._find_workspace_writer(tx, path), goal_source=source)
        yield turn
        trace = turn.trace
        if not write or trace is None:
            return
        scope = scope_key(trace.principal, trace.session_id)
        session = tx.session(scope)
        for record in turn.records:
            session.append(record)
        revision_changed = trace != previous
        if revision_changed:
            if previous is None:
                trace = bind_initial_plan(trace, tx)
                turn.trace = trace
                turn.goal_source = self._goal_job_source(tx, trace)
            self._write_revision(tx, turn, trace, previous, session)
            if trace.final_message is not None:
                selection = tx.queued_plan(scope)
                if selection is not None and selection.target_turn_id == trace.turn_id:
                    settled = selection.model_copy(update={"state": "refused", "reason": "原任务已结束"})
                    settle_plan_selection(tx, scope, settled, trace)
        if turn.new_result is not None:
            new_result = turn.new_result
            result_session = tx.session(scope_key(new_result.principal, new_result.session_id))
            self._write_revision(tx, DeferredTurnTransaction(new_result, turn.state, origin=turn.source),
                                 new_result, None, result_session)
            for change in _changes(tx, new_result, None, state=None, prior_state=None):
                result_session.append(change)
        now = datetime.now(UTC)
        if source is not None and source.state != source_state:
            tx.save_deferred(source.trace.turn_id, source.state, source.ready_at(now))
        waiting = turn.state.waiting
        if waiting and not waiting.wake_requested and tx.team_pending(trace.turn_id):
            turn.state = turn.state.model_copy(update={"waiting": waiting.model_copy(update={"wake_requested": True})})
        ready_at = turn.ready_at(now)
        if turn.state != state or (revision_changed and (saved is not None or ready_at is not None)):
            tx.save_deferred(origin_id, turn.state, ready_at)
        if (turn.source is not None and turn.goal_source is None and
                (turn.state.deliveries != state.deliveries or turn.state.closed_parents != state.closed_parents)):
            self._refresh_goal_readiness(tx, turn.source, now)
        if self.subscriptions and TurnActivityFacts.from_committed(trace, turn.state).terminal is not None:
            tx.finish(trace.turn_scope)
        if trace.source_platform == "web" and not trace.session_id.startswith("child_"):
            for change in chain(_changes(tx, trace, previous, state=turn.state, prior_state=state),
                                deferred_changes(state, turn.state, trace)):
                session.append(change)
            if source is not None and source.state != source_state:
                for change in deferred_changes(source_state, source.state, trace):
                    session.append(change)

    def _commit_job_outputs(self, tx: SessionFacts, turn: DeferredTurnTransaction,
                            trace: InteractionTrace, previous: InteractionTrace | None, session: SessionAppend) -> None:
        for item in trace.inputs[len(previous.inputs) if previous is not None else 0:]:
            notice = item.consumed_notice if isinstance(item, ActionObservation) else None
            if notice is None:
                continue
            if turn.consume_local_job_output(notice, trace):
                continue
            source = tx.latest(notice.parent.turn_id)
            state = tx.deferred_state(notice.parent.turn_id)
            if source is None or state is None:
                raise ConversationOperationConflict("后台输出来源不存在")
            delivery = DeferredTurnTransaction(source, state, result_turn_open=tx.is_result_turn_open)
            delivery.consume_job_output(notice, trace)
            if source.source_platform == "web" and not source.session_id.startswith("child_"):
                for change in deferred_changes(state, delivery.state, trace):
                    session.append(change)
            tx.save_deferred(notice.parent.turn_id, delivery.state, delivery.ready_at(datetime.now(UTC)))

    def _write_revision(
        self, tx: SessionFacts, turn: DeferredTurnTransaction,
        trace: InteractionTrace, previous: InteractionTrace | None, session: SessionAppend,
    ) -> None:
        validate_revision(trace, previous, turn.expected_revision)
        queued = tx.steers(trace.turn_id) if (
            trace.final_message is not None or trace.steering != (previous.steering if previous else ())
        ) else ()
        check_steering_commit(trace, previous, queued)
        if (trace.final_message is not None and trace.final_message.disposition == "answer"
                and tx.team_pending(trace.turn_id)):
            raise ConversationDeferredPending(unread=True)
        self._commit_job_outputs(tx, turn, trace, previous, session)
        turn.close_after_workspace_rejection()
        turn.check_final(previous)
        turn.check_delivery_inputs(previous)
        if previous is None:
            _admit_turn(tx, trace, session)
        tx.insert_revision(trace, previous)
        kind = _interaction_kind(trace)
        if kind != _interaction_kind(previous):
            tx.set_interaction(trace.turn_id, kind)
        ready_at = model_work_ready_at(trace)
        if ready_at != (model_work_ready_at(previous) if previous else None):
            tx.set_model_work(trace.turn_id, ready_at)
        step, facts = new_step_facts(trace, previous)
        if facts or trace.final_message is not None:
            tx.bind_context(trace, step, facts)
        if queued:
            for change in tx.finish_steers(trace, previous):
                session.append(change)

    def ready_deferred_turns(self, *, principal: AuthenticatedPrincipal | None = None,
                             session_id: SessionId | None = None) -> tuple[ParentTaskBinding, ...]:
        now = datetime.now(UTC)
        scope = scope_key(principal, session_id) if principal is not None and session_id is not None else None
        with self.transaction(write=False) as tx:
            parents = []
            for turn_id, state in tx.due(now.timestamp(), scope):
                trace = tx.latest(turn_id)
                turn = DeferredTurnTransaction(trace, state, result_turn_open=tx.is_result_turn_open,
                                                goal_source=self._goal_job_source(tx, trace))
                parents.extend(turn.ready_parents(now))
            return tuple(parents)

    @staticmethod
    def _find_workspace_writer(tx: SessionFacts, output_path: str) -> str | None:
        for turn_id, state in tx.reservations(output_path):
            trace = tx.latest(turn_id)
            if trace is None:
                raise ConversationOperationConflict("产物写入者缺少所属轮次")
            writer = state.active_writer_for(output_path, turn_finished=trace.final_message is not None)
            if writer is not None:
                return writer
        return None
