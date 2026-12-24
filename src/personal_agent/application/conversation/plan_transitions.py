"""Decide plan selections and reviews from facts read in the caller's transaction."""

from __future__ import annotations

from dataclasses import dataclass

from personal_agent.kernel.contracts.scope import ExecutionScope

from .execution_time import deadline_elapsed
from personal_agent.plugins.core.session_data.deferred_journal import DeferredTurnTransaction
from .errors import ConversationOperationConflict, ConversationOperationNotFound
from .models import ActionObservation, ConversationAnswerSegment, FinalMessage, InteractionTrace
from .plan_mode import (
    PlanChange,
    PlanModeCommand,
    PlanModeSelection,
    PlanModeState,
    PlanReviewResolution,
    PlanReviewVote,
    direct_user_task,
    unsafe_execution_actions,
)


def prior_plan_review(trace: InteractionTrace | None, scope: ExecutionScope,
                       request_id: str, vote: PlanReviewVote) -> PlanReviewResolution | None:
    if (trace is None or (trace.principal, trace.session_id) != (scope.principal, scope.session_id)
            or not direct_user_task(trace)):
        raise ConversationOperationNotFound("轮次不存在")
    state = trace.plan_mode
    review = next((r for r in state.reviews if r.call_id == request_id), None) if state else None
    if review is None:
        raise ConversationOperationNotFound("计划审阅请求不存在")
    if (review.plan_id, review.revision) != (vote.plan_id, vote.revision):
        raise ConversationOperationConflict("答复与原计划版本不符")
    prior = next((item for item in state.decisions if item.call_id == request_id), None)
    if prior is not None and (prior.decision, prior.feedback) != (vote.decision, vote.feedback):
        raise ConversationOperationConflict("该计划已有决定")
    if prior is None and deadline_elapsed(trace.run_deadline_at):
        raise ConversationOperationConflict("该轮次的计划审阅已到期")
    return prior


def write_plan_review(turn: DeferredTurnTransaction, scope: ExecutionScope,
                       request_id: str, vote: PlanReviewVote, *, channel_available: bool) -> PlanReviewResolution:
    trace = turn.trace
    if (prior := prior_plan_review(trace, scope, request_id, vote)) is not None:
        return prior
    if not channel_available or trace.pending_plan_review is None or trace.plan_mode is None:
        raise ConversationOperationConflict("待审计划的身份或版本已变化")
    state, resolution = trace.plan_mode.resolve(vote)
    changes = {"revision": trace.revision + 1, "plan_mode": state}
    if vote.decision in {"approve", "revise"}:
        turn.schedule_continuation()
    else:
        changes["final_message"] = FinalMessage(disposition="limitation",
            segments=(ConversationAnswerSegment(text="用户已取消规划，本轮结束。"),))
    turn.trace = trace.model_copy(update=changes)
    return resolution


def plan_selection_change(selection: PlanModeSelection, trace: InteractionTrace | None = None,
                           *, revision: int | None = None) -> PlanChange:
    state = trace.plan_mode if trace is not None else None
    phase = selection.state if selection.state != "applied" else state.phase if state else "planning"
    return PlanChange(turn_id=selection.target_turn_id, plan_id=state.plan_id if state else None,
                      plan_revision=state.revision if state else 0, phase=phase,
                      trace_revision=revision or (trace.revision if trace else None), selection=selection)


def unsafe_plan_reason(trace: InteractionTrace) -> str | None:
    if trace.plan_mode is not None:
        return None
    actions = unsafe_execution_actions(trace)
    if not actions:
        return None
    observed = {item.action_id: item.capability_id for item in trace.inputs if isinstance(item, ActionObservation)}
    names = tuple(dict.fromkeys(observed.get(action_id, action_id) for action_id in actions))
    return f"已开始非规划安全操作（{'、'.join(names)}），无法追认为事前审阅。"


def cancel_plan_turn(trace: InteractionTrace) -> InteractionTrace:
    state = trace.plan_mode
    if state is None or not state.active:
        raise ConversationOperationConflict("当前任务没有可取消的规划")
    return trace.model_copy(update={"revision": trace.revision + 1, "plan_mode": state.cancel(),
        "final_message": FinalMessage(disposition="limitation",
            segments=(ConversationAnswerSegment(text="用户已取消规划，本轮结束。"),))})


@dataclass(frozen=True, slots=True)
class PlanSelectionChange:
    selection: PlanModeSelection
    active: InteractionTrace | None
    dropped: PlanModeSelection | None


def choose_plan_mode(command: PlanModeCommand, tail: InteractionTrace | None,
                     queued: PlanModeSelection | None) -> PlanSelectionChange:
    active = tail if (tail is not None and direct_user_task(tail) and tail.final_message is None) else None
    if command.target_turn_id is not None and (active is None or active.turn_id != command.target_turn_id):
        raise ConversationOperationNotFound("可规划的用户轮次不存在")
    dropped = None
    target_turn_id = active.turn_id if active is not None else None
    selection = PlanModeSelection(client_request_id=command.client_request_id, action=command.action,
                                  target_turn_id=target_turn_id, state="queued")
    if command.action == "enter":
        if queued is not None:
            raise ConversationOperationConflict("会话已有待生效的规划选择")
        if active is not None:
            if active.plan_mode is not None and active.plan_mode.active:
                selection = selection.model_copy(update={"state": "applied"})
            elif (reason := unsafe_plan_reason(active)) is not None:
                selection = selection.model_copy(update={"state": "refused", "reason": reason})
    else:
        if queued is not None and queued.action == "cancel":
            raise ConversationOperationConflict("当前规划正在等待取消")
        if queued is not None:
            dropped = queued.model_copy(update={"state": "cancelled"})
        if active is not None and active.plan_mode is not None and active.plan_mode.active:
            if active.pending_main_decision is None and active.preparing_model_step is None:
                active = cancel_plan_turn(active)
                selection = selection.model_copy(update={"state": "cancelled"})
        else:
            selection = selection.model_copy(update={"state": "cancelled"})
    return PlanSelectionChange(selection, active, dropped)


def plan_at_step(trace: InteractionTrace, selection: PlanModeSelection) -> tuple[InteractionTrace, PlanModeSelection]:
    if selection.action == "cancel":
        return cancel_plan_turn(trace), selection.model_copy(update={"state": "cancelled"})
    if (reason := unsafe_plan_reason(trace)) is not None:
        return trace, selection.model_copy(update={"state": "refused", "reason": reason})
    state = trace.plan_mode
    if state is None:
        state = PlanModeState.enter(trace.turn_id, "explicit", trace.current_step_no)
    elif state.phase == "approved":
        state = state.reopen()
    return trace.model_copy(update={"plan_mode": state}), selection.model_copy(update={"state": "applied"})


def initial_plan(trace: InteractionTrace, pending: PlanModeSelection | None, *,
                 requested: bool) -> tuple[InteractionTrace, PlanModeSelection | None]:
    one_shot = pending if pending is not None and pending.target_turn_id is None and pending.action == "enter" else None
    if not requested and one_shot is None:
        return trace, None
    selected = trace.model_copy(update={"plan_mode": PlanModeState.enter(trace.turn_id, "explicit", 0)})
    if one_shot is None:
        return selected, None
    return selected, one_shot.model_copy(update={"state": "applied", "target_turn_id": trace.turn_id})
