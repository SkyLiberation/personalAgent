"""Atomically receive deferred results and bind them to a Conversation step."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from personal_agent.application.conversation.analysis_tasks import delegated_trace
from personal_agent.application.conversation.deferred_results import (
    DeferredBudgetLimits,
    DeferredDelivery,
    DeferredReservation,
    DeferredTurnState,
    DeferredUsage,
    DeferredWait,
    DeferredWaiting,
    can_finish_with_jobs,
    parent_task,
)
from personal_agent.application.conversation.errors import (
    ConversationDeferredPending,
    ConversationOperationConflict,
    ConversationOperationNotFound,
)
from personal_agent.application.conversation.models import (
    ActionObservation,
    DecisionFeedback,
    DelegatedTurnSource,
    InteractionTrace,
)
from personal_agent.application.conversation.session_inbox import submitted_turn_id
from personal_agent.kernel.contracts.background import (
    CompletionNotice,
    DeferredWorkRef,
    ParentTaskBinding,
)
from personal_agent.kernel.contracts.scope import ExecutionScope, TurnId

from .records import PluginRecord
from .journal import TurnJournal, validate_trace_change


@dataclass(slots=True)
class DeferredTurnTransaction:
    trace: InteractionTrace | None
    state: DeferredTurnState
    expected_revision: int | None = None
    read_turn: Callable[[TurnId], InteractionTrace | None] | None = None
    workspace_writer: Callable[[str], str | None] | None = None
    origin: InteractionTrace | None = None
    result_turn_open: Callable[[TurnId], bool] | None = None
    new_result: InteractionTrace | None = None
    goal_source: DeferredTurnTransaction | None = None
    records: tuple[PluginRecord, ...] = ()

    @property
    def source(self) -> InteractionTrace | None:
        return self.origin or self.trace

    def schedule_continuation(self) -> None:
        if self.trace is None or self.trace.final_message is not None:
            raise ConversationOperationConflict("已结束的轮次无法继续")
        self.state = self.state.model_copy(update={"continuation_parent": parent_task(self.trace)})

    def can_deliver_finished_jobs(self) -> bool:
        trace = self.source
        return (trace is not None and can_finish_with_jobs(trace) and not trace.execution_restrictions
                and trace.final_message is not None and trace.final_message.disposition == "answer"
                and parent_task(trace) not in self.state.closed_parents)

    def job_wakeups(self, now: datetime) -> tuple[CompletionNotice, ...]:
        limits = self.state.limits
        if (not self.can_deliver_finished_jobs() or limits is None
                or limits.job_result_delivery != "wakeup" or limits.deadline_at <= now):
            return ()
        return tuple(item for item in self.state.pending(parent_task(self.source))
                     if item.work.kind == "job" and not item.suppress_wakeup)

    def pending_step(self, parent: ParentTaskBinding) -> tuple[CompletionNotice, ...]:
        if self.trace is None or parent in self.state.closed_parents:
            return ()
        consumer = self.trace.turn_id if self.origin is not None else None
        waiting = self.state.waiting
        refs = waiting.wait.refs if waiting is not None else ()
        return (*self.state.pending(parent, consumer=consumer), *self.goal_job_notices(refs, datetime.now(UTC)))

    def readable_goal_source(self) -> DeferredTurnTransaction | None:
        source = self.goal_source
        if (source is None or not source.can_deliver_finished_jobs() or self.trace is None
                or parent_task(source.trace) != self.trace.goal_job_origin):
            return None
        return source

    def goal_job_notices(self, refs: tuple[DeferredWorkRef, ...], now: datetime) -> tuple[CompletionNotice, ...]:
        source = self.readable_goal_source()
        if source is None or source.state.limits is None or source.state.limits.deadline_at <= now:
            return ()
        waking = source.state.limits.job_result_delivery == "wakeup"
        return tuple(item for item in source.state.pending(parent_task(source.trace))
                     if item.work.kind == "job" and (item.work in refs or (waking and not item.suppress_wakeup)))

    def wait_work(self, parent: ParentTaskBinding) -> tuple[set[DeferredWorkRef], set[DeferredWorkRef]]:
        known = self.state.known_work(parent)
        unfinished = set(self.state.unfinished(parent))
        if (source := self.readable_goal_source()) is not None:
            origin = parent_task(source.trace)
            known.update(work for work in source.state.known_work(origin) if work.kind == "job")
            unfinished.update(work for work in source.state.unfinished(origin) if work.kind == "job")
        return known, unfinished

    def claim(self, notices: tuple[CompletionNotice, ...], step_no: int, consumer: TurnId) -> None:
        if not notices:
            return
        selected = {(item.parent, item.delivery_id) for item in notices}
        for owner in (self, self.goal_source):
            if owner is not None:
                owner.state = owner.state.model_copy(update={"deliveries": tuple(
                    item.model_copy(update={"step_no": step_no, "consumer_turn_id": consumer})
                    if (item.notice.parent, item.notice.delivery_id) in selected else item
                    for item in owner.state.deliveries)})

    def receive(self, notice: CompletionNotice) -> bool:
        source = self.require_turn(notice.parent)
        existing = next((item.notice for item in self.state.deliveries
                         if item.notice.delivery_id == notice.delivery_id), None)
        if existing is not None:
            if existing != notice:
                raise ConversationOperationConflict("同一后台投递标识已用于不同内容")
            return False
        reservations = self.state.reservations
        reserved = next((item for item in reservations if item.parent == notice.parent and item.work == notice.work), None)
        if reserved is None:
            raise ConversationOperationNotFound("后台结果缺少原任务登记")
        if not notice.holds_capacity and reserved.actual is None:
            actual = self._work_usage(reserved)
            reservations = tuple(item.model_copy(update={"actual": actual}) if item is reserved else item
                                 for item in reservations)
        late = (notice.parent in self.state.closed_parents or
                (source.final_message is not None and (notice.work.kind != "job"
                  or source.final_message.disposition != "answer")))
        self.state = self.state.model_copy(update={
            "reservations": reservations,
            "deliveries": (*self.state.deliveries, DeferredDelivery(notice=notice, late=late)),
        })
        return True

    def consume_job_output(self, notice: CompletionNotice, trace: InteractionTrace) -> None:
        if (notice.work.kind != "job" or trace.principal != notice.parent.principal
                or trace.session_id != notice.parent.session_id or trace.current_step_no < 1):
            raise ConversationOperationConflict("后台输出读取缺少同一会话内的工具步骤")
        self.receive(notice)
        self.state = self.state.model_copy(update={"deliveries": tuple(
            item.model_copy(update={"consumer_turn_id": trace.turn_id, "step_no": trace.current_step_no, "via_tool": True})
            if item.notice.delivery_id == notice.delivery_id and item.step_no is None
            and item.consumer_turn_id in {None, trace.turn_id} else item
            for item in self.state.deliveries)})

    def consume_local_job_output(self, notice: CompletionNotice, trace: InteractionTrace) -> bool:
        if self.source is not None and notice.parent == parent_task(self.source):
            self.consume_job_output(notice, trace)
            return True
        if notice.parent != trace.goal_job_origin:
            return False
        source = self.readable_goal_source()
        if source is None:
            raise ConversationOperationConflict("Goal 作业来源已关闭")
        source.consume_job_output(notice, trace)
        return True

    def require_turn(self, parent: ParentTaskBinding) -> InteractionTrace:
        trace = self.source
        if trace is None or parent != parent_task(trace):
            raise ConversationOperationNotFound("后台工作所属会话轮次不存在")
        return trace

    def child_activations(self, parent: ParentTaskBinding, *, active_only: bool = False) -> tuple[DelegatedTurnSource, ...]:
        trace = self.require_turn(parent)
        if active_only and (trace.final_message is not None or parent in self.state.closed_parents):
            return ()
        return tuple(DelegatedTurnSource(parent=parent, child_session_id=item.child_ref, activation_id=item.work.id)
                     for item in self.state.reservations
                     if item.parent == parent and item.work.kind == "activation" and item.child_ref is not None
                     and (not active_only or item.actual is None))

    def _work_usage(self, item: DeferredReservation) -> DeferredUsage:
        if item.actual is not None:
            return item.actual
        if item.child_ref is None:
            return DeferredUsage()
        if self.read_turn is None:
            raise ConversationOperationConflict("当前事务无法读取子会话")
        source = DelegatedTurnSource(parent=item.parent, child_session_id=item.child_ref, activation_id=item.work.id)
        child = delegated_trace(source, self.read_turn)
        if child is None:  # External activation or a local worker that never started.
            return DeferredUsage()
        return DeferredUsage(tokens=child.usage.total_tokens, steps=child.usage.model_turns)

    def tree_usage(self, parent: ParentTaskBinding, *, exclude: TurnId | None = None) -> DeferredUsage:
        """Charge committed turns once. The caller supplies its own in-progress usage."""
        root = self.require_turn(parent)
        tokens = steps = 0
        if root.turn_id != exclude:
            tokens, steps = root.usage.total_tokens, root.usage.model_turns
        for item in self.state.reservations:
            if item.parent != parent or item.child_ref is None:
                continue
            if exclude is not None and submitted_turn_id(parent.principal, item.child_ref, item.work.id) == exclude:
                continue
            usage = self._work_usage(item)
            tokens += usage.tokens
            steps += usage.steps
        return DeferredUsage(tokens=tokens, steps=steps)

    def close_after_workspace_rejection(self) -> None:
        if self.trace is None or self.origin is not None or self.state == DeferredTurnState():
            return
        if any(item.receipt is not None and item.receipt.status != "applied"
               for item in self.trace.workspace_changes):
            self.state = self.state.close(parent_task(self.trace))

    def check_final(self, previous: InteractionTrace | None) -> None:
        if self.trace is None:
            return
        if previous is not None and previous.final_message is not None:
            if self.state != DeferredTurnState() and self.trace.final_message != previous.final_message:
                raise ConversationOperationConflict("后台工作所属轮次已最终交付")
            return
        if self.trace.final_message is None or self.trace.final_message.disposition != "answer":
            return
        if self.origin is not None:
            if self.pending_step(parent_task(self.origin)):
                raise ConversationDeferredPending(unread=True)
            return
        unread = bool(self.pending_step(parent_task(self.trace)))
        unfinished = self.state.unfinished()
        if unread or any(work.kind != "job" for work in unfinished) or (
                unfinished and not can_finish_with_jobs(self.trace)):
            raise ConversationDeferredPending(unread=unread)

    def check_delivery_inputs(self, previous: InteractionTrace | None) -> None:
        if self.trace is None or (previous is not None and self.trace.inputs == previous.inputs):
            return
        projected = tuple(item.deferred_notice for item in self.trace.inputs
                          if isinstance(item, ActionObservation) and item.deferred_notice is not None)
        claimed = sorted((item for owner in (self, self.goal_source) if owner is not None
                          for item in owner.state.deliveries
                          if item.consumer_turn_id == self.trace.turn_id and item.step_no is not None and not item.via_tool),
                         key=lambda item: item.step_no or 0)
        if projected != tuple(item.notice for item in claimed):
            raise ConversationOperationConflict("后台结果的模型输入必须来源于已领取的投递")

    def ready_parents(self, now: datetime) -> tuple[ParentTaskBinding, ...]:
        if self.origin is None and self.can_resume():
            parent = parent_task(self.trace)
            if parent in self.state.closed_parents:
                return ()
            waiting = self.state.waiting
            if waiting is None and self.goal_job_notices((), now):
                return (parent,)
            if waiting is not None and any(item.work in waiting.wait.refs
                                           for item in self.goal_job_notices(waiting.wait.refs, now)):
                return (waiting.parent,)
            return self.state.ready_parents(now)
        source = self.source
        if source is None:
            return ()
        active_result = self.result_turn_open is not None and any(
            item.consumer_turn_id is not None and item.consumer_turn_id != source.turn_id
            and not item.via_tool and self.result_turn_open(item.consumer_turn_id)
            for item in self.state.deliveries
        )
        return (parent_task(source),) if active_result or self.job_wakeups(now) else ()

    def can_resume(self) -> bool:
        trace = self.trace
        return (trace is not None and trace.final_message is None
                and trace.pending_mcp_approval is None
                and not any(item.pending_approval or (item.receipt is not None and item.receipt.status != "applied")
                            for item in trace.workspace_changes)
                and trace.pending_plan_review is None and trace.pending_question is None)

    def ready_at(self, now: datetime) -> float | None:
        if self.ready_parents(now):
            return 0.0
        if not self.can_resume() or self.state.waiting is None:
            return None
        deadline = self.state.waiting.wait.deadline
        return deadline.timestamp() if deadline is not None else None


class DeferredConversationJournal:
    """Own task reservations, result delivery and settlement in the shared turn transaction."""

    def __init__(self, journal: TurnJournal) -> None:
        self._store = journal

    def get(self, turn_id: TurnId) -> InteractionTrace | None:
        return self._store.readonly.get(turn_id)

    @staticmethod
    def _check_deferred_scope(scope: ExecutionScope, parent: ParentTaskBinding) -> None:
        if (scope.turn_id != parent.turn_id or scope.session_id != parent.session_id
                or scope.principal != parent.principal or scope.task_id is not None):
            raise PermissionError("后台结果的任务绑定与会话作用域不一致")

    def enqueue(self, notice: CompletionNotice, *, record: PluginRecord | None = None) -> bool:
        """Accept an immutable receipt once, including receipts arriving after closure."""
        with self._store.turn(notice.parent.turn_id, write=True) as turn:
            accepted = turn.receive(notice)
            if accepted and record is not None:
                turn.records += (record,)
            return accepted

    def pending_deliveries(self, parent: ParentTaskBinding, *,
                           consumer: TurnId | None = None) -> tuple[CompletionNotice, ...]:
        with self._store.turn(consumer or parent.turn_id) as turn:
            turn.require_turn(parent)
            return turn.pending_step(parent) if turn.trace is not None and turn.trace.final_message is None else ()

    def reportable_deliveries(self, parent: ParentTaskBinding, *,
                              consumer: TurnId | None = None) -> tuple[CompletionNotice, ...]:
        with self._store.turn(parent.turn_id) as turn:
            turn.require_turn(parent)
            return tuple(item.notice for item in turn.state.deliveries if item.notice.parent == parent
                         and not item.late and item.consumer_turn_id == (consumer or parent.turn_id)
                         and item.step_no is not None)

    def job_result_candidates(self, parent: ParentTaskBinding) -> tuple[CompletionNotice, ...]:
        with self._store.turn(parent.turn_id) as turn:
            turn.require_turn(parent)
            return turn.job_wakeups(datetime.now(UTC))

    def has_pending_job_work(self, parent: ParentTaskBinding) -> bool:
        with self._store.turn(parent.turn_id) as turn:
            turn.require_turn(parent)
            return (turn.can_deliver_finished_jobs()
                    and (any(work.kind == "job" for work in turn.state.unfinished(parent))
                         or any(item.work.kind == "job" for item in turn.state.pending(parent))))

    def assign_job_result(self, trace: InteractionTrace) -> bool:
        source = trace.job_result
        if source is None:
            raise ValueError("缺少后台结果轮来源")
        with self._store.turn(source.origin.turn_id, write=True) as turn:
            turn.require_turn(source.origin)
            candidates = turn.job_wakeups(datetime.now(UTC))
            selected = tuple(item for item in candidates if item.delivery_id in source.delivery_ids)
            if tuple(item.delivery_id for item in selected) != source.delivery_ids:
                return False
            if tuple(dict.fromkeys(item.work for item in selected)) != source.works:
                raise ConversationOperationConflict("后台结果轮来源与已登记回执不一致")
            turn.state = turn.state.model_copy(update={"deliveries": tuple(
                item.model_copy(update={"consumer_turn_id": trace.turn_id})
                if item.notice.delivery_id in source.delivery_ids else item for item in turn.state.deliveries)})
            turn.new_result = trace
            return True

    def job_execution_allowed(self, parent: ParentTaskBinding) -> bool:
        with self._store.turn(parent.turn_id) as turn:
            trace = turn.source
            return (trace is not None and parent_task(trace) == parent
                    and parent not in turn.state.closed_parents and not trace.execution_restrictions
                    and (trace.final_message is None or trace.final_message.disposition == "answer"))

    def claim_for_step(
        self, scope: ExecutionScope, parent: ParentTaskBinding, notices: tuple[CompletionNotice, ...],
        change: Callable[[InteractionTrace], InteractionTrace],
    ) -> InteractionTrace:
        """Commit the exact materialized batch and its new paid-request binding together."""
        if scope.session_id != parent.session_id or scope.principal != parent.principal or scope.task_id is not None:
            raise PermissionError("后台结果的任务绑定与会话作用域不一致")
        with self._store.exclusive_run(scope.turn_id), self._store.turn(scope.turn_id, write=True) as turn:
            turn.require_turn(parent)
            trace = turn.trace
            if trace is None or trace.final_message is not None or (
                    parent in turn.state.closed_parents and (turn.origin is None or notices)):
                raise ConversationOperationConflict("后台结果所属任务已关闭")
            pending = turn.pending_step(parent)
            selected = {(item.parent, item.delivery_id) for item in notices}
            if tuple(item for item in pending if (item.parent, item.delivery_id) in selected) != notices:
                raise ConversationOperationConflict("后台结果不再属于本次可领取输入")
            changed = validate_trace_change(change(trace), trace)
            prior = trace.model_decisions
            record = changed.model_decisions[-1] if len(changed.model_decisions) == len(prior) + 1 else None
            if (record is None or record.step_no is None or record.status != "pending" or record.consumed
                    or record.input_start != len(changed.inputs) or changed.inputs[:len(trace.inputs)] != trace.inputs
                    or changed.model_decisions[:-1] != prior):
                raise ConversationOperationConflict("领取后台结果必须同时登记一个新模型步骤")
            added = changed.inputs[len(trace.inputs):]
            if (any(not isinstance(item, ActionObservation) or (
                    (item.deferred_notice is None) == (item.injected_context is None)) for item in added)
                    or tuple(item.deferred_notice for item in added if item.deferred_notice is not None) != notices):
                raise ConversationOperationConflict("后台模型步骤输入与领取记录不一致")
            waiting = turn.state.waiting
            resuming_wait = turn.origin is None and waiting is not None and waiting.parent == parent
            turn.claim(notices, record.step_no, trace.turn_id)
            turn.state = turn.state.model_copy(update={
                "waiting": None if resuming_wait else waiting,
                "continuation_parent": parent if resuming_wait or any(item.parent != parent for item in notices)
                    else turn.state.continuation_parent,
            })
            turn.trace = changed
            return changed

    def register_wait(
        self, scope: ExecutionScope, parent: ParentTaskBinding, wait: DeferredWait,
        change: Callable[[InteractionTrace, bool], InteractionTrace],
    ) -> InteractionTrace:
        """Commit await_results feedback and its waiting state against the same inbox."""
        self._check_deferred_scope(scope, parent)
        with self._store.exclusive_run(parent.turn_id), self._store.turn(parent.turn_id, write=True) as turn:
            trace = turn.require_turn(parent)
            state = turn.state
            if trace.final_message is not None or parent in state.closed_parents:
                raise ConversationOperationConflict("后台结果所属任务已关闭")
            known, unfinished = turn.wait_work(parent)
            if not set(wait.refs).issubset(known):
                raise ConversationOperationConflict("等待引用必须属于原任务")
            prior_wait = state.waiting
            if prior_wait is not None and prior_wait.parent != parent:
                raise ConversationOperationConflict("另一任务仍在等待后台结果")
            refs = tuple(dict.fromkeys(item for item in wait.refs if item in unfinished))
            related = tuple(item.work for item in turn.goal_job_notices(wait.refs, datetime.now(UTC))
                            if item.work in wait.refs)
            unread = bool(related) or any(item.work in wait.refs for item in state.pending(parent))
            deadlines = [value for value in (wait.deadline, state.limits.deadline_at if state.limits else None)
                         if value is not None]
            if (source := turn.readable_goal_source()) is not None and source.state.limits is not None:
                known_jobs = source.state.known_work(parent_task(source.trace))
                if any(ref in known_jobs for ref in wait.refs):
                    deadlines.append(source.state.limits.deadline_at)
            deadline = min(deadlines, default=None)
            ready = unread or not refs
            changed = validate_trace_change(change(trace, ready), trace)
            if changed == trace:
                raise ConversationOperationConflict("登记等待必须提交当前工具回执")
            waiting = None if ready and not related else DeferredWaiting(parent=parent, wake_requested=ready,
                wait=wait.model_copy(update={"refs": tuple(dict.fromkeys((*refs, *related))), "deadline": deadline}))
            turn.state = state.model_copy(update={"waiting": waiting})
            turn.trace = changed
            return changed

    def waiting_for(self, parent: ParentTaskBinding) -> DeferredWait | None:
        with self._store.turn(parent.turn_id) as turn:
            trace = turn.require_turn(parent)
            waiting = turn.state.waiting
            if (trace.final_message is None and waiting is not None and waiting.parent == parent
                    and not waiting.wake_requested):
                return waiting.wait
            return None

    def resume_deferred(self, scope: ExecutionScope, parent: ParentTaskBinding, *, steering: bool = False) -> bool:
        self._check_deferred_scope(scope, parent)
        with self._store.exclusive_run(parent.turn_id), self._store.turn(parent.turn_id, write=True) as turn:
            trace = turn.require_turn(parent)
            if trace.final_message is not None or parent in turn.state.closed_parents:
                return False
            waiting = turn.state.waiting
            if waiting is not None and waiting.parent != parent:
                return False
            ready = steering or parent in turn.ready_parents(datetime.now(UTC))
            if ready and waiting is not None and not waiting.wake_requested:
                if (not steering and waiting.wait.deadline is not None and waiting.wait.deadline <= datetime.now(UTC)
                        and not any(item.work in waiting.wait.refs for item in turn.pending_step(parent))):
                    _, unfinished = turn.wait_work(parent)
                    running = [item.model_dump_json() for item in waiting.wait.refs if item in unfinished]
                    feedback = DecisionFeedback(
                        action_id=f"deferred-timeout:{trace.current_step_no}", reason_code="deferred_wait_timeout",
                        message="本次等待已到期。仍未返回的作业继续执行。",
                        required_repair="根据已取得的结果继续，或按需另行等待这些引用：" + ", ".join(running),
                    )
                    turn.trace = trace.model_copy(update={"revision": trace.revision + 1, "inputs": (*trace.inputs, feedback)})
                turn.state = turn.state.model_copy(update={"waiting": waiting.model_copy(update={"wake_requested": True})})
            return ready

    def reserve_work(
        self, parent: ParentTaskBinding, *, work: DeferredWorkRef, limits: DeferredBudgetLimits,
        admit: Callable[[DeferredUsage, DeferredTurnState, DeferredBudgetLimits, DeferredReservation], bool],
        child_ref: str | None = None, output_paths: tuple[str, ...] = (), record: PluginRecord | None = None,
    ) -> bool:
        candidate = DeferredReservation(parent=parent, work=work,
                                        child_ref=child_ref, output_paths=output_paths)
        with self._store.turn(parent.turn_id, write=True) as turn:
            trace = turn.require_turn(parent)
            state = turn.state
            if trace.final_message is not None or parent in state.closed_parents:
                return False
            existing = next((item for item in state.reservations if item.work == work), None)
            if existing is not None:
                if existing.model_copy(update={"actual": None}) != candidate:
                    raise ConversationOperationConflict("后台工作预留标识已绑定其他输入")
                return True
            limits = state.limits or limits
            usage = turn.tree_usage(parent) if limits.metered else DeferredUsage()
            if (not admit(usage, state, limits, candidate)
                    or any(state.writer_for(path) not in (None, child_ref) for path in output_paths)
                    or (turn.workspace_writer is not None and any(
                        turn.workspace_writer(path) not in (None, child_ref) for path in output_paths))):
                return False
            if record is not None:
                turn.records += (record,)
            turn.state = state.model_copy(update={"limits": limits, "reservations": (*state.reservations, candidate)})
            return True

    def shared_budget(self, parent: ParentTaskBinding, *, exclude: TurnId) -> tuple[DeferredBudgetLimits | None, DeferredUsage]:
        with self._store.turn(parent.turn_id) as turn:
            turn.require_turn(parent)
            limits = turn.state.limits
            if limits is None or not limits.metered:
                return limits, DeferredUsage()
            return limits, turn.tree_usage(parent, exclude=exclude)

    def budget_limits(self, parent: ParentTaskBinding) -> DeferredBudgetLimits | None:
        with self._store.turn(parent.turn_id) as turn:
            turn.require_turn(parent)
            return turn.state.limits

    def active_work(self, parent: ParentTaskBinding) -> tuple[DeferredWorkRef, ...]:
        with self._store.turn(parent.turn_id) as turn:
            turn.require_turn(parent)
            return turn.state.unfinished(parent)

    def close_deferred(self, parent: ParentTaskBinding) -> None:
        with self._store.turn(parent.turn_id, write=True) as turn:
            turn.require_turn(parent)
            turn.state = turn.state.close(parent)

    def open_parent_trace(self, parent: ParentTaskBinding) -> InteractionTrace | None:
        """Return the same revision whose binding and open state were checked."""
        with self._store.turn(parent.turn_id) as turn:
            trace = turn.trace
            if (trace is None or trace.final_message is not None or parent_task(trace) != parent
                    or parent in turn.state.closed_parents):
                return None
            return trace

    def deferred_closed(self, parent: ParentTaskBinding) -> bool:
        with self._store.turn(parent.turn_id) as turn:
            turn.require_turn(parent)
            return parent in turn.state.closed_parents

    def known_work(self, parent: ParentTaskBinding, work: DeferredWorkRef) -> bool:
        with self._store.turn(parent.turn_id) as turn:
            trace = turn.require_turn(parent)
            return (trace.final_message is None
                    and parent not in turn.state.closed_parents and work in turn.wait_work(parent)[0])

    def writer_for(self, parent: ParentTaskBinding, output_path: str) -> str | None:
        with self._store.turn(parent.turn_id) as turn:
            turn.require_turn(parent)
            return turn.state.writer_for(output_path)
