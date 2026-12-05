"""Admission rules for the optional Conversation working plan."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import cast
from uuid import uuid4

from pydantic import BaseModel

from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS

from .control_tools import ControlTool, ControlToolCall, ControlToolContext, ControlToolResult, control_definition
from .models import (
    ActionObservation,
    ConversationWorkingPlan,
    ConversationWorkingPlanStep,
    DecisionFeedback,
    InteractionTrace,
    ModelCallDisposition,
    WorkingPlanProposal,
    WorkingPlanStepProposal,
    WORKING_PLAN_MAX_STEPS,
)


def _render_step(step: ConversationWorkingPlanStep, prompts: PromptCatalog) -> str:
    return prompts.render(
        "conversation.context.plan_step", step_id=step.step_id,
        status=prompts.get(f"conversation.context.state.{step.status}").template,
        description=step.description,
    )


def render_working_plan(plan: ConversationWorkingPlan, *, prompts: PromptCatalog) -> str:
    steps = "\n".join(_render_step(step, prompts) for step in plan.steps)
    grounding = (prompts.render("conversation.context.plan_basis", grounding=plan.grounding)
                 if plan.grounding else "")
    return prompts.render("conversation.plan_context", goal=plan.goal, grounding=grounding,
                          steps=steps or prompts.get("conversation.plan.empty").template)


def render_working_plan_recovery(plan: ConversationWorkingPlan, *, prompts: PromptCatalog) -> str:
    """Project enough of the current Journal plan to continue without its receipt."""
    pending = "\n".join(_render_step(step, prompts) for step in plan.steps if step.status == "pending")
    active = next((step for step in plan.steps if step.status == "in_progress"), None)
    return prompts.render(
        "conversation.plan.recovery",
        identity=prompts.render("conversation.context.control.plan", plan_id=plan.plan_id, revision=plan.revision),
        goal=plan.goal,
        pending=pending or prompts.get("conversation.plan.recovery.none").template,
        completed=sum(step.status == "completed" for step in plan.steps),
        active=_render_step(active, prompts) if active else prompts.get("conversation.plan.recovery.none").template,
        next_step=prompts.render("conversation.plan.recovery.resume", step_id=active.step_id)
        if active else prompts.get("conversation.plan.recovery.choose").template,
    )


def supersede_pending_working_plan(
    working_plan: ConversationWorkingPlan,
    affected: Callable[[ConversationWorkingPlanStep], bool] | None = None,
) -> ConversationWorkingPlan:
    """End provisional obligations without fabricating execution evidence."""
    changed_ids = {
        step.step_id
        for step in working_plan.steps
        if step.status in {"pending", "in_progress"} and (affected is None or affected(step))
    }
    if not changed_ids:
        return working_plan
    return working_plan.model_copy(update={
        "revision": working_plan.revision + 1,
        "steps": tuple(
            step.model_copy(update={"status": "superseded"})
            if step.step_id in changed_ids else step
            for step in working_plan.steps
        ),
    })


def _same_plan_content(
    proposal: WorkingPlanProposal,
    current: ConversationWorkingPlan,
) -> bool:
    return (
        proposal.goal == current.goal
        and proposal.grounding == current.grounding
        and tuple(
            (step.step_id, step.description, step.status)
            for step in proposal.steps
        )
        == tuple(
            (step.step_id, step.description, step.status)
            for step in current.steps
        )
    )


def _starts_new_plan(
    current: ConversationWorkingPlan | None,
    *,
    result_delivered: bool,
) -> bool:
    """Progress is revisable; only a committed answer closes its plan lifecycle."""
    return current is None or result_delivered


class WorkingPlanArguments(WorkingPlanProposal):
    wait_for_user: bool = False


PlanTurnsReader = Callable[[InteractionTrace], Iterable[InteractionTrace]]


def working_plan_tool(prompts: PromptCatalog, session_turns: PlanTurnsReader) -> ControlTool:
    schema = WorkingPlanProposal.model_json_schema()
    schema["properties"]["wait_for_user"] = {
        "type": "boolean", "default": False,
        "description": prompts.get("conversation.working_plan.wait_for_user").template,
    }

    def review_in_order(arguments: BaseModel) -> bool:
        return cast(WorkingPlanArguments, arguments).wait_for_user

    def settle(call: ControlToolCall, context: ControlToolContext) -> ControlToolResult:
        proposal = cast(WorkingPlanArguments, call.arguments)
        current = context.working_plan
        if proposal.wait_for_user and not proposal.steps:
            return ControlToolResult(feedback=DecisionFeedback(
                action_id=call.call_id, reason_code="working_plan_required_for_wait",
                message="Waiting for user review requires a formal working plan.",
                repairable_fields=("working_plan", "wait_for_user"),
                required_repair="Provide a nonempty plan to review, or set wait_for_user false.",
            ))
        delivered = current is not None and plan_result_delivered(current, session_turns(context.trace))
        feedback = admit_plan_review(
            proposal, current=current, review_required="plan_review" in context.trace.execution_restrictions,
            unsafe_execution_started=_unsafe_execution_started(context), result_delivered=delivered,
        )
        plan = current
        if feedback is None:
            feedback, plan = admit_working_plan(
                proposal, current=current, inputs=context.trace.inputs, wait_for_user=proposal.wait_for_user,
                result_delivered=delivered, prompts=prompts,
            )
        if feedback is not None:
            return ControlToolResult(feedback=feedback.model_copy(update={"action_id": call.call_id}))
        if proposal.wait_for_user and any((item.plan_id, item.revision) == (plan.plan_id, plan.revision)
                                          for item in context.trace.plan_review_resolutions):
            return ControlToolResult(feedback=DecisionFeedback(
                action_id=call.call_id, reason_code="plan_review_already_resolved",
                message="这个版本的工作计划已有用户决定。按已记录的决定继续工作。",
            ))
        reading = proposal.steps is None
        if not reading and not proposal.wait_for_user and plan is current and not context.has_business_calls:
            return ControlToolResult(feedback=_no_plan_progress(call.call_id, plan))
        return ControlToolResult(disposition=ModelCallDisposition(
            call_id=call.call_id, operation="read_working_plan" if reading else "working_plan", status="accepted",
            plan_id=plan.plan_id if plan else None, plan_revision=plan.revision if plan else None,
            working_plan_snapshot=plan, plan_waiting=proposal.wait_for_user,
            plan_review_message=prompts.get("conversation.service.plan_review_ready").template
            if proposal.wait_for_user else None,
        ))

    return ControlTool(control_definition(
        "control_working_plan", "working_plan", prompts.get("conversation.working_plan.description").render(),
        schema, failure="provider_action_working_plan_payload_invalid",
    ), WorkingPlanArguments, settle, review_in_order)


def _unsafe_execution_started(context: ControlToolContext) -> bool:
    """Earlier work is safe for review only if its recorded capability was planning-safe."""
    trace = context.trace
    planning_safe = {item.action_id for item in trace.inputs
                     if isinstance(item, ActionObservation) and item.planning_safe_at_dispatch}
    return any(action_id not in planning_safe for action_id in trace.execution_order)


def required_plan_review_feedback() -> DecisionFeedback:
    return DecisionFeedback(
        action_id="working_plan",
        reason_code="plan_review_boundary_required",
        message=(
            "The user explicitly requested a reviewable plan before execution, but "
            "the proposed final message has no admitted working plan."
        ),
        repairable_fields=("working_plan", "wait_for_user"),
        immutable_fields=("messages", "inputs"),
        required_repair=(
            "If required evidence is not yet present, use only planning_safe actions. "
            "Then call the working-plan action with the grounded plan, "
            "wait_for_user true. The step settles before the user sees the plan. Do not place a prose plan in FinalMessage."
        ),
    )


def admit_plan_review(
    proposal: WorkingPlanArguments,
    *,
    current: ConversationWorkingPlan | None,
    review_required: bool,
    unsafe_execution_started: bool = False,
    result_delivered: bool = False,
) -> DecisionFeedback | None:
    if proposal.steps is None or not (review_required or proposal.wait_for_user):
        return None
    starts_new_plan = _starts_new_plan(current, result_delivered=result_delivered)
    if starts_new_plan and unsafe_execution_started:
        return DecisionFeedback(
            action_id="working_plan",
            reason_code="working_plan_review_too_late",
            message=(
                "A new plan cannot be sent for review "
                "after execution outside the planning-safe exploration boundary "
                "has started."
            ),
            repairable_fields=("working_plan",),
            immutable_fields=("inputs",),
            required_repair=(
                "Continue the already-started work without introducing a formal plan, "
                "or return a truthful final limitation. On a new turn, create the plan "
                "before executing any non-planning-safe action."
            ),
        )
    if proposal.wait_for_user:
        return None
    return DecisionFeedback(
        action_id="working_plan",
        reason_code="working_plan_review_required",
        message=(
            "The user requested to review the working plan before execution."
        ),
        repairable_fields=("wait_for_user",),
        immutable_fields=("working_plan",),
        required_repair=(
            "Return the working plan with wait_for_user true. Only use actions allowed by the current planning restriction."
        ),
    )


def admit_working_plan(
    proposal: WorkingPlanProposal,
    *,
    current: ConversationWorkingPlan | None,
    inputs: tuple,
    wait_for_user: bool = False,
    result_delivered: bool = False,
    prompts: PromptCatalog = DEFAULT_PROMPTS,
) -> tuple[DecisionFeedback | None, ConversationWorkingPlan | None]:
    if proposal.steps is None:
        return None, current
    starts_new_plan = _starts_new_plan(current, result_delivered=result_delivered)
    previous = None if starts_new_plan else current
    goal = proposal.goal if proposal.goal is not None else previous.goal if previous else None
    if goal is None or (starts_new_plan and not proposal.steps):
        return DecisionFeedback(
            action_id="working_plan", reason_code="working_plan_create_incomplete",
            message=prompts.get("conversation.plan.create_incomplete").template,
            repairable_fields=("goal", "steps"),
            required_repair=prompts.get("conversation.plan.create_repair").template,
        ), None

    current_by_id = {step.step_id: step for step in previous.steps if step.status != "superseded"} if previous else {}
    steps = proposal.steps
    step_ids = tuple(step.step_id for step in steps if step.step_id is not None)
    if len(step_ids) != len(set(step_ids)):
        return DecisionFeedback(
            action_id="working_plan",
            reason_code="duplicate_plan_step_id",
            message="Working-plan step IDs must be unique.",
            repairable_fields=("steps",),
            required_repair="Return one unique step_id per user-visible obligation.",
        ), None
    unknown = sorted(set(step_ids) - current_by_id.keys())
    changed_bound = [
        step.step_id for step in steps if step.step_id in current_by_id
        and current_by_id[step.step_id].completion_action_ids
        and step.description != current_by_id[step.step_id].description
    ]
    if unknown or changed_bound:
        return DecisionFeedback(
            action_id="working_plan",
            reason_code="working_plan_step_binding_invalid",
            message=prompts.render(
                "conversation.plan.step_binding_invalid", unknown=unknown, changed_bound=changed_bound,
            ),
            repairable_fields=("steps",), required_repair=prompts.render("conversation.plan.step_binding_repair"),
        ), None

    if proposal.merge and previous is not None:
        updates = {step.step_id: step for step in steps if step.step_id is not None}
        merged = []
        for step_id, current_step in current_by_id.items():
            update = updates.get(step_id)
            if update is None:
                update = WorkingPlanStepProposal(
                    step_id=step_id, description=current_step.description, status=current_step.status,
                )
            elif "status" not in update.model_fields_set:
                update = update.model_copy(update={"status": current_step.status})
            merged.append(update)
        steps = (*merged, *(step for step in steps if step.step_id is None))

    if len(steps) > WORKING_PLAN_MAX_STEPS:
        return DecisionFeedback(
            action_id="working_plan", reason_code="working_plan_step_limit",
            message=prompts.render("conversation.plan.step_limit", limit=WORKING_PLAN_MAX_STEPS),
            repairable_fields=("steps", "merge"),
            required_repair=prompts.render("conversation.plan.step_limit_repair", limit=WORKING_PLAN_MAX_STEPS),
        ), None
    active_count = sum(step.status == "in_progress" for step in steps)
    if wait_for_user and active_count:
        return DecisionFeedback(
            action_id="working_plan",
            reason_code="waiting_plan_has_active_step",
            message="A working plan awaiting user review cannot have an active step.",
            repairable_fields=("steps",),
            immutable_fields=("wait_for_user",),
            required_repair="Keep every unfinished step pending until the user authorizes execution.",
        ), None
    if active_count > 1:
        return DecisionFeedback(
            action_id="working_plan",
            reason_code="working_plan_active_step_required",
            message=prompts.render("conversation.plan.active_step_limit"),
            repairable_fields=("steps",),
            immutable_fields=("goal", "grounding"),
            required_repair=prompts.render("conversation.plan.active_step_repair"),
        ), None
    grounding = proposal.grounding if proposal.grounding is not None else previous.grounding if previous else ""
    resolved = proposal.model_copy(update={"goal": goal, "grounding": grounding, "steps": steps})
    if previous is not None and _same_plan_content(resolved, previous):
        return None, current

    def materialize_step(step):
        step_id = step.step_id or f"wstep_{uuid4().hex[:16]}"
        existing = current_by_id.get(step_id)
        execution_ids = tuple(item.action_id for item in inputs if isinstance(item, ActionObservation)
                              and item.status == "succeeded" and item.plan_step_id == step_id)
        historical = existing.completion_action_ids if existing else ()
        return ConversationWorkingPlanStep(step_id=step_id, description=step.description, status=step.status,
            completion_action_ids=tuple(dict.fromkeys((*historical, *execution_ids))))
    plan = ConversationWorkingPlan(
        plan_id=(
            current.plan_id
            if current is not None and not starts_new_plan
            else f"wplan_{uuid4().hex[:16]}"
        ),
        revision=(current.revision + 1 if current is not None else 1),
        goal=goal,
        grounding=grounding,
        steps=tuple(materialize_step(step) for step in steps),
    )
    return None, plan


def active_working_plan_step_id(
    working_plan: ConversationWorkingPlan | None,
) -> str | None:
    """Return the canonical active step without inferring one from action content."""
    if working_plan is None:
        return None
    active = tuple(
        step.step_id for step in working_plan.steps if step.status == "in_progress"
    )
    return active[0] if len(active) == 1 else None


def _no_plan_progress(call_id: str, admitted_plan: ConversationWorkingPlan | None) -> DecisionFeedback:
    return DecisionFeedback(
        action_id=call_id,
        reason_code="continue_turn_no_progress",
        working_plan_revision=(
            admitted_plan.revision if admitted_plan is not None else None
        ),
        message=(
            "ContinueTurn did not change the working plan, execute an action, "
            "or wait for the user."
        ),
        repairable_fields=(
            "actions",
            "working_plan",
            "wait_for_user",
        ),
        immutable_fields=("messages", "inputs"),
        required_repair=(
            "Keep an unchanged plan unchanged and submit the next necessary concrete "
            "action, a genuinely revised plan, wait for the user, or provide the complete answer as your reply."
        ),
    )


def complete_working_plan(
    working_plan: ConversationWorkingPlan,
    *,
    inputs: tuple,
) -> ConversationWorkingPlan:
    """Record the plan state associated with a delivered result."""
    unresolved_ids = tuple(
        step.step_id
        for step in working_plan.steps
        if step.status in {"pending", "in_progress"}
    )
    if not unresolved_ids:
        return working_plan
    successful_action_ids_by_step = {
        step_id: tuple(
            item.action_id
            for item in inputs
            if isinstance(item, ActionObservation)
            and item.status == "succeeded"
            and item.plan_step_id == step_id
        )
        for step_id in unresolved_ids
    }
    unresolved = set(unresolved_ids)
    return working_plan.model_copy(update={
        "revision": working_plan.revision + 1,
        "steps": tuple(
            step.model_copy(update={
                "status": "completed",
                "completion_action_ids": successful_action_ids_by_step[step.step_id],
            })
            if step.step_id in unresolved
            else step
            for step in working_plan.steps
        ),
    })
__all__ = [
    "active_working_plan_step_id",
    "admit_plan_review",
    "admit_working_plan",
    "complete_working_plan",
    "required_plan_review_feedback",
    "supersede_pending_working_plan",
]


def plan_result_delivered(
    working_plan: ConversationWorkingPlan, traces: Iterable[InteractionTrace],
) -> bool:
    """Read the existing accepted answer; step progress is not delivery evidence."""
    return any(
        trace.working_plan is not None
        and trace.working_plan.plan_id == working_plan.plan_id
        and trace.final_message is not None
        and trace.final_message.disposition == "answer"
        for trace in traces
    )
