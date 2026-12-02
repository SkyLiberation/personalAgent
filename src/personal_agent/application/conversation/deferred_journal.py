"""Atomically receive deferred results and bind them to a Conversation step."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime

from personal_agent.kernel.contracts.background import CompletionNotice, DeferredWorkRef, ParentTaskBinding
from personal_agent.kernel.contracts.scope import ExecutionScope, TurnId

from .deferred_results import (
    DeferredBudgetLimits, DeferredDelivery, DeferredReservation, DeferredTurnState, DeferredUsage,
    DeferredWait, DeferredWaiting, parent_task,
)
from .errors import ConversationDeferredPending, ConversationOperationConflict, ConversationOperationNotFound
from .models import ActionObservation, InteractionTrace


@dataclass(slots=True)
class DeferredTurnTransaction:
    trace: InteractionTrace | None
    state: DeferredTurnState
    expected_revision: int | None = None
    workspace_writer: Callable[[str], str | None] | None = None

    def require_turn(self, parent: ParentTaskBinding) -> InteractionTrace:
        trace = self.trace
        if trace is None or parent != parent_task(trace):
            raise ConversationOperationNotFound("后台工作所属会话轮次不存在")
        return trace

    def close_after_workspace_rejection(self) -> None:
        if self.trace is None or self.state == DeferredTurnState():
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
        unread = bool(self.state.pending())
        if unread or self.state.unfinished():
            raise ConversationDeferredPending(unread=unread)

    def check_delivery_inputs(self, previous: InteractionTrace | None) -> None:
        if self.trace is None or (previous is not None and self.trace.inputs == previous.inputs):
            return
        projected = tuple(item.deferred_notice for item in self.trace.inputs
                          if isinstance(item, ActionObservation) and item.deferred_notice is not None)
        claimed = sorted((item for item in self.state.deliveries if item.step_no is not None),
                         key=lambda item: item.step_no or 0)
        if projected != tuple(item.notice for item in claimed):
            raise ConversationOperationConflict("后台结果的模型输入必须来源于已领取的投递")

    def ready_parents(self, now: datetime) -> tuple[ParentTaskBinding, ...]:
        if not self.can_resume():
            return ()
        return self.state.ready_parents(now)

    def can_resume(self) -> bool:
        trace = self.trace
        return (trace is not None and trace.final_message is None
                and not any(item.receipt is None or item.receipt.status != "applied" for item in trace.workspace_changes)
                and trace.pending_plan_review is None)

    def ready_at(self, now: datetime) -> float | None:
        if self.ready_parents(now):
            return 0.0
        if not self.can_resume() or self.state.waiting is None:
            return None
        deadline = self.state.waiting.wait.deadline
        return deadline.timestamp() if deadline is not None else None


class DeferredConversationJournal:
    """Application invariants shared by the memory and durable adapters."""

    def _deferred_turn(self, turn_id: TurnId, *, write: bool = False) -> AbstractContextManager[DeferredTurnTransaction]:
        raise NotImplementedError

    def exclusive_run(self, run_ref: str) -> AbstractContextManager[None]:
        raise NotImplementedError

    @staticmethod
    def _check_deferred_scope(scope: ExecutionScope, parent: ParentTaskBinding) -> None:
        if (scope.turn_id != parent.turn_id or scope.session_id != parent.session_id
                or scope.principal != parent.principal or scope.task_id is not None):
            raise PermissionError("后台结果的任务绑定与会话作用域不一致")

    @staticmethod
    def _validate_trace_change(changed: InteractionTrace, trace: InteractionTrace) -> InteractionTrace:
        if changed.turn_id != trace.turn_id:
            raise ConversationOperationConflict("后台结果不能改写所属轮次")
        return InteractionTrace.model_validate(changed.model_dump(mode="python"))

    def enqueue(self, notice: CompletionNotice) -> bool:
        """Accept an immutable receipt once, including receipts arriving after closure."""
        with self._deferred_turn(notice.parent.turn_id, write=True) as turn:
            trace = turn.require_turn(notice.parent)
            if (existing := next((item.notice for item in turn.state.deliveries
                                  if item.notice.delivery_id == notice.delivery_id), None)) is not None:
                if existing != notice:
                    raise ConversationOperationConflict("同一后台投递标识已用于不同内容")
                return False
            late = (trace.final_message is not None
                    or notice.parent in turn.state.closed_parents)
            turn.state = turn.state.model_copy(update={"deliveries": (*turn.state.deliveries,
                                                                       DeferredDelivery(notice=notice, late=late))})
            return True

    def pending_deliveries(self, parent: ParentTaskBinding) -> tuple[CompletionNotice, ...]:
        with self._deferred_turn(parent.turn_id) as turn:
            trace = turn.require_turn(parent)
            return turn.state.pending(parent) if trace.final_message is None else ()

    def reportable_deliveries(self, parent: ParentTaskBinding) -> tuple[CompletionNotice, ...]:
        with self._deferred_turn(parent.turn_id) as turn:
            turn.require_turn(parent)
            return tuple(item.notice for item in turn.state.deliveries
                         if item.notice.parent == parent and not item.late)

    def claim_for_step(
        self, scope: ExecutionScope, parent: ParentTaskBinding, notices: tuple[CompletionNotice, ...],
        change: Callable[[InteractionTrace], InteractionTrace],
    ) -> InteractionTrace:
        """Commit the exact materialized batch and its new paid-request binding together."""
        self._check_deferred_scope(scope, parent)
        with self.exclusive_run(parent.turn_id), self._deferred_turn(parent.turn_id, write=True) as turn:
            trace = turn.require_turn(parent)
            if trace.final_message is not None or parent in turn.state.closed_parents:
                raise ConversationOperationConflict("后台结果所属任务已关闭")
            pending = turn.state.pending(parent)
            selected = {item.delivery_id for item in notices}
            if tuple(item for item in pending if item.delivery_id in selected) != notices:
                raise ConversationOperationConflict("后台结果不再属于本次可领取输入")
            changed = self._validate_trace_change(change(trace), trace)
            prior = trace.model_decisions
            record = changed.model_decisions[-1] if len(changed.model_decisions) == len(prior) + 1 else None
            if (record is None or record.step_no is None or record.status != "pending" or record.consumed
                    or record.input_start != len(changed.inputs) or changed.inputs[:len(trace.inputs)] != trace.inputs
                    or changed.model_decisions[:-1] != prior):
                raise ConversationOperationConflict("领取后台结果必须同时登记一个新模型步骤")
            added = changed.inputs[len(trace.inputs):]
            if (len(added) != len(notices) or any(not isinstance(item, ActionObservation)
                    or item.deferred_notice != notice for item, notice in zip(added, notices))):
                raise ConversationOperationConflict("后台模型步骤输入与领取记录不一致")
            waiting = turn.state.waiting
            resuming_wait = waiting is not None and waiting.parent == parent
            turn.state = turn.state.model_copy(update={
                "deliveries": tuple(item.model_copy(update={"step_no": record.step_no})
                                    if item.notice.delivery_id in selected else item for item in turn.state.deliveries),
                "waiting": None if resuming_wait else waiting,
                "continuation_parent": parent if resuming_wait else turn.state.continuation_parent,
            })
            turn.trace = changed
            return changed

    def register_wait(
        self, scope: ExecutionScope, parent: ParentTaskBinding, wait: DeferredWait,
        change: Callable[[InteractionTrace, bool], InteractionTrace],
    ) -> InteractionTrace:
        """Commit await_results feedback and its waiting state against the same inbox."""
        self._check_deferred_scope(scope, parent)
        with self.exclusive_run(parent.turn_id), self._deferred_turn(parent.turn_id, write=True) as turn:
            trace = turn.require_turn(parent)
            state = turn.state
            if trace.final_message is not None or parent in state.closed_parents:
                raise ConversationOperationConflict("后台结果所属任务已关闭")
            if not set(wait.refs).issubset(state.known_work(parent)):
                raise ConversationOperationConflict("等待引用必须属于原任务")
            prior_wait = state.waiting
            if prior_wait is not None and prior_wait.parent != parent:
                raise ConversationOperationConflict("另一任务仍在等待后台结果")
            unfinished = set(state.unfinished(parent))
            refs = tuple(dict.fromkeys(item for item in wait.refs if item in unfinished))
            unread = any(item.work in wait.refs for item in state.pending(parent))
            deadlines = [value for value in (wait.deadline, state.limits.deadline_at if state.limits else None)
                         if value is not None]
            deadline = min(deadlines, default=None)
            ready = unread or not refs or (deadline is not None and deadline <= datetime.now(UTC))
            changed = self._validate_trace_change(change(trace, ready), trace)
            if changed == trace:
                raise ConversationOperationConflict("登记等待必须提交当前工具回执")
            waiting = None if ready else DeferredWaiting(parent=parent, wait=wait.model_copy(
                update={"refs": refs, "deadline": deadline},
            ))
            turn.state = state.model_copy(update={"waiting": waiting})
            turn.trace = changed
            return changed

    def waiting_for(self, parent: ParentTaskBinding) -> DeferredWait | None:
        with self._deferred_turn(parent.turn_id) as turn:
            trace = turn.require_turn(parent)
            waiting = turn.state.waiting
            if (trace.final_message is None and waiting is not None and waiting.parent == parent
                    and not waiting.wake_requested):
                return waiting.wait
            return None

    def resume_deferred(self, scope: ExecutionScope, parent: ParentTaskBinding, *, steering: bool = False) -> bool:
        self._check_deferred_scope(scope, parent)
        with self.exclusive_run(parent.turn_id), self._deferred_turn(parent.turn_id, write=True) as turn:
            trace = turn.require_turn(parent)
            if trace.final_message is not None or parent in turn.state.closed_parents:
                return False
            waiting = turn.state.waiting
            if waiting is not None and waiting.parent != parent:
                return False
            ready = steering or parent in turn.ready_parents(datetime.now(UTC))
            if ready and waiting is not None:
                turn.state = turn.state.model_copy(update={"waiting": waiting.model_copy(update={"wake_requested": True})})
            return ready

    def reserve_work(
        self, parent: ParentTaskBinding, *, work: DeferredWorkRef, limits: DeferredBudgetLimits,
        tokens: int, steps: int, child_ref: str | None = None, output_paths: tuple[str, ...] = (),
    ) -> bool:
        candidate = DeferredReservation(parent=parent, work=work, allowance=DeferredUsage(tokens=tokens, steps=steps),
                                        child_ref=child_ref, output_paths=output_paths)
        with self._deferred_turn(parent.turn_id, write=True) as turn:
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
            charge = state.budget_charge()
            active_slots = {item.child_ref or item.work.id for item in state.reservations
                            if item.actual is None and item.work.kind == work.kind}
            active_slots.add(child_ref or work.id)
            max_slots = limits.max_activations if work.kind == "activation" else limits.max_jobs
            max_activations_reached = work.kind == "activation" and sum(
                item.work.kind == "activation" for item in state.reservations) >= limits.max_total_activations
            if (len(active_slots) > max_slots or max_activations_reached or limits.deadline_at <= datetime.now(UTC)
                    or trace.usage.total_tokens + charge.tokens + tokens + limits.parent_tokens > limits.max_total_tokens
                    or trace.usage.model_turns + charge.steps + steps + limits.parent_steps > limits.max_steps
                    or any(state.writer_for(path) not in (None, child_ref) for path in output_paths)
                    or (turn.workspace_writer is not None and any(
                        turn.workspace_writer(path) not in (None, child_ref) for path in output_paths))):
                return False
            turn.state = state.model_copy(update={"limits": limits, "reservations": (*state.reservations, candidate)})
            return True

    def settle_work(self, parent: ParentTaskBinding, work: DeferredWorkRef, *, tokens: int, steps: int) -> None:
        actual = DeferredUsage(tokens=tokens, steps=steps)
        with self._deferred_turn(parent.turn_id, write=True) as turn:
            turn.require_turn(parent)
            state = turn.state
            existing = next((item for item in state.reservations if item.work == work and item.parent == parent), None)
            if existing is None:
                raise ConversationOperationNotFound("后台工作额度预留不存在")
            if existing.actual is not None:
                if existing.actual != actual:
                    raise ConversationOperationConflict("已结算的后台额度不可改写")
                return
            turn.state = state.model_copy(update={"reservations": tuple(
                existing.model_copy(update={"actual": actual}) if item is existing else item
                for item in state.reservations)})

    def budget_charge(self, parent: ParentTaskBinding) -> DeferredUsage:
        with self._deferred_turn(parent.turn_id) as turn:
            turn.require_turn(parent)
            return turn.state.budget_charge()

    def budget_limits(self, parent: ParentTaskBinding) -> DeferredBudgetLimits | None:
        with self._deferred_turn(parent.turn_id) as turn:
            turn.require_turn(parent)
            return turn.state.limits

    def active_work(self, parent: ParentTaskBinding) -> tuple[DeferredWorkRef, ...]:
        with self._deferred_turn(parent.turn_id) as turn:
            turn.require_turn(parent)
            return turn.state.unfinished(parent)

    def close_deferred(self, parent: ParentTaskBinding) -> None:
        with self._deferred_turn(parent.turn_id, write=True) as turn:
            turn.require_turn(parent)
            turn.state = turn.state.close(parent)

    def parent_open(self, parent: ParentTaskBinding) -> bool:
        with self._deferred_turn(parent.turn_id) as turn:
            trace = turn.trace
            return (trace is not None and trace.final_message is None and parent_task(trace) == parent
                    and parent not in turn.state.closed_parents)

    def deferred_closed(self, parent: ParentTaskBinding) -> bool:
        with self._deferred_turn(parent.turn_id) as turn:
            turn.require_turn(parent)
            return parent in turn.state.closed_parents

    def known_work(self, parent: ParentTaskBinding, work: DeferredWorkRef) -> bool:
        with self._deferred_turn(parent.turn_id) as turn:
            trace = turn.require_turn(parent)
            return (trace.final_message is None
                    and parent not in turn.state.closed_parents and work in turn.state.known_work(parent))

    def writer_for(self, parent: ParentTaskBinding, output_path: str) -> str | None:
        with self._deferred_turn(parent.turn_id) as turn:
            turn.require_turn(parent)
            return turn.state.writer_for(output_path)
