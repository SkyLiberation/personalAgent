"""Choose the public references that a Conversation transaction can publish."""

from collections.abc import Callable

from ..deferred_results import DeferredTurnState
from ..errors import ConversationOperationConflict
from ..models import InteractionTrace
from ..plan_mode import PlanChange
from ..task_identity import task_binding
from .activity import TurnActivityFacts, activity_changes
from .session_observation import Change, DeferredChange, TaskTurnPhase, TodoChange, TurnChange, visible_plan_mode
from .visible_messages import MessageDraft, MessageSlot, visible_message_drafts


def _activity_facts(trace: InteractionTrace, state: DeferredTurnState | None) -> TurnActivityFacts:
    if state is None or trace.final_message is not None:
        return TurnActivityFacts(trace, False, False)
    waiting = (state.waiting is not None and state.waiting.parent.turn_id == trace.turn_id
               and not state.waiting.wake_requested)
    closed = any(item.turn_id == trace.turn_id for item in state.closed_parents)
    return TurnActivityFacts(trace, waiting, closed)


def _drafts(facts: TurnActivityFacts) -> tuple[MessageDraft, ...]:
    return visible_message_drafts(facts.trace, waiting=facts.waiting, deferred_closed=facts.deferred_closed)


def _added_messages(
    previous: tuple[MessageDraft, ...], current: tuple[MessageDraft, ...], published: tuple[MessageSlot, ...],
) -> tuple[MessageSlot, ...]:
    stored = {slot.slot: slot for slot in published}
    drafts = {draft.slot: draft.reference() for draft in current}
    if any(reference != stored[key] for key, reference in drafts.items() if key in stored):
        raise ConversationOperationConflict("已提交可见消息不可改写")
    stable = {"request", "supplement", "question_reply", "progress", "answer"}
    if any(draft.slot not in drafts for draft in previous
           if draft.kind in stable or draft.slot.startswith("progress:")):
        raise ConversationOperationConflict("已提交可见消息不可删除")
    return tuple(slot for key, slot in drafts.items() if key not in stored)


def turn_updates(
    trace: InteractionTrace, previous: InteractionTrace | None, *,
    state: DeferredTurnState | None, prior_state: DeferredTurnState | None,
    load_number: Callable[[], int], load_published_slots: Callable[[], tuple[MessageSlot, ...]],
) -> tuple[Change, ...]:
    if trace.source_platform != "web" or trace.session_id.startswith("child_"):
        return ()
    before = _activity_facts(previous, prior_state) if previous is not None else None
    current = _activity_facts(trace, state)
    activity = activity_changes(before, current)
    prior_steps = {item.step_no for item in previous.main_steps if item.consumed} if previous else set()
    steps = tuple(item.step_no for item in trace.main_steps if item.consumed and item.step_no not in prior_steps)
    drafts = _drafts(current)
    old_drafts = _drafts(before) if before is not None else ()
    binding = task_binding(trace)
    previous_binding = task_binding(previous) if previous is not None else None
    plan_after = visible_plan_mode(trace)
    plan_before = visible_plan_mode(previous) if previous is not None else None
    plan_changed = plan_after is not None and plan_after != plan_before
    todo = trace.todo
    todo_changed = todo is not None and (previous is None or previous.todo is None or todo.ref != previous.todo.ref)
    if (before is not None and previous is not None and not steps and not activity
            and not plan_changed and not todo_changed
            and (current.waiting, current.deferred_closed) == (before.waiting, before.deferred_closed)
            and drafts == old_drafts and binding == previous_binding
            and (trace.pending_model_retry, trace.failure) == (previous.pending_model_retry, previous.failure)
            and (current.disposition, current.pending_interaction) == (before.disposition, before.pending_interaction)):
        return ()
    added = _added_messages(old_drafts, drafts, load_published_slots()) if drafts != old_drafts else ()
    phase: TaskTurnPhase | None = None
    if binding is not None:
        if previous is None or (previous_binding is None and trace.final_message is None):
            phase = "started"
        elif trace.final_message is not None and previous.final_message is None:
            phase = "delivered"
        elif (current.waiting and (before is None or not before.waiting)
              or current.pending_interaction is not None and (before is None or current.pending_interaction != before.pending_interaction)):
            phase = "waiting"
    ref = TurnChange(turn_id=trace.turn_id, revision=trace.revision, number=load_number(), started=previous is None,
        closed_steps=steps, waiting=current.waiting, deferred_closed=current.deferred_closed,
        job_origin=trace.job_result.origin.turn_id if trace.job_result else None,
        job_deliveries=trace.job_result.delivery_ids if trace.job_result and previous is None else (),
        task_origin=binding.turn_id if binding is not None else None, task_phase=phase, message_slots=added)
    items: list[Change] = [ref, *activity]
    if plan_after is not None and plan_changed:
        revision = plan_after.reviews[-1].revision if plan_after.reviews else 0
        items.append(PlanChange(turn_id=trace.turn_id, plan_id=plan_after.plan_id, plan_revision=revision,
                                phase=plan_after.phase, trace_revision=trace.revision))
    if todo is not None and todo_changed:
        items.append(TodoChange(todo_ref=todo.ref, trace_revision=trace.revision))
    return tuple(items)


def deferred_changes(before: DeferredTurnState, after: DeferredTurnState,
                     consumer: InteractionTrace) -> tuple[DeferredChange, ...]:
    if before.deliveries == after.deliveries:
        return ()
    prior = {item.notice.delivery_id: item for item in before.deliveries}
    result = []
    for item in after.deliveries:
        notice = item.notice
        previous = prior.get(notice.delivery_id)
        if previous is None:
            result.append(DeferredChange(kind=notice.work.kind, origin_turn_id=notice.parent.turn_id,
                                         delivery_id=notice.delivery_id, state="received"))
        if item.step_no is not None and (previous is None or previous.step_no is None):
            revision = consumer.revision if consumer.turn_id == item.consumer_turn_id else None
            result.append(DeferredChange(kind=notice.work.kind, origin_turn_id=notice.parent.turn_id,
                delivery_id=notice.delivery_id, state="claimed", turn_id=item.consumer_turn_id,
                step_no=item.step_no, revision=revision))
    return tuple(result)
