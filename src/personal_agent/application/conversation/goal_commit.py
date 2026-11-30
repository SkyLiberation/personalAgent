"""Recheck accepted Goal updates at the conversation revision boundary."""
from pydantic import ValidationError

from .analysis_tasks import TaskHistorySource, select_goal_task, task_traces
from .errors import ConversationOperationConflict
from .goal_changes import GoalPatchRejected, apply_goal_patch
from .goal_maintenance import admit_goal_maintenance
from .goal_models import (
    GoalMaintenanceInvocation, GoalOperationRecord, GoalPatchProposal, SUBMIT_GOAL_PATCH, goal_verification_action_id,
)
from .model_history import prior_analysis_turns
from .models import ActionObservation, InteractionTrace, ModelDecisionRecord
from .verification_admission import INTERACTION_VERIFICATION_CAPABILITY, observed_receipts


def validate_goal_extension(
    previous: InteractionTrace, trace: InteractionTrace, history_source: TaskHistorySource,
) -> None:
    if trace.action_goal_reviews[:len(previous.action_goal_reviews)] != previous.action_goal_reviews:
        raise ConversationOperationConflict("action goal reviews are immutable")
    if trace.goal_operations[:len(previous.goal_operations)] != previous.goal_operations:
        raise ConversationOperationConflict("accepted goal operations are immutable")
    new_operations = trace.goal_operations[len(previous.goal_operations):]
    if len(new_operations) > 1:
        raise ConversationOperationConflict("one goal operation may be committed per decision")
    for operation in new_operations:
        caller = next((item for item in trace.model_decisions
                       if item.step_no == operation.decision_turn), None)
        if (operation.run_ref != trace.turn_id or caller is None or caller.assistant is None
                or operation.call_id not in caller.assistant.call_ids
                or not any(item.call_id == operation.call_id
                           and item.operation == ("read_current_goal" if operation.operation == "read" else "maintain_goal")
                           and item.status == "accepted" for item in caller.dispositions)):
            raise ConversationOperationConflict("goal operation is not bound to an accepted native call")
        if operation.operation != "read":
            _check_goal_commit(previous, operation, caller, history_source)
            reference = operation.verification_ref
            if not trace.feature_flags_binding.goal_verification:
                if reference is not None:
                    raise ConversationOperationConflict("未启用目标核验的操作不能绑定通过回执")
                continue
            expected = goal_verification_action_id(operation.run_ref, operation.decision_turn, operation.call_id)
            observation = next((item for item in trace.inputs
                if isinstance(item, ActionObservation) and item.action_id == expected), None)
            receipts = observed_receipts((observation,) if observation is not None else (),
                capability_names=frozenset({INTERACTION_VERIFICATION_CAPABILITY}))
            if (reference is None or reference.kind != "tool_result" or reference.action_id != expected
                    or len(receipts) != 1 or receipts[0].checked_kind != "goal"
                    or receipts[0].verdict != "passed"
                    or receipts[0].verified_draft != operation.verification_text()):
                raise ConversationOperationConflict("goal operation lacks its exact passed verification")


def _check_goal_commit(
    previous: InteractionTrace, operation: GoalOperationRecord, caller: ModelDecisionRecord,
    history_source: TaskHistorySource,
) -> None:
    call = next((call for call in caller.assistant.payload.get("tool_calls", ())
                 if call.get("id") == operation.call_id), None)
    function = call.get("function", {}) if call else {}
    if operation.patch is None or function.get("name") != SUBMIT_GOAL_PATCH:
        raise ConversationOperationConflict("goal update must carry its original patch")
    try:
        original = GoalPatchProposal.model_validate_json(function["arguments"]).to_patch()
    except (KeyError, ValidationError) as error:
        raise ConversationOperationConflict("original goal patch is invalid") from error
    if original != operation.patch:
        raise ConversationOperationConflict("goal operation differs from the submitted patch")
    branch = prior_analysis_turns(previous, task_traces(previous, history_source))
    try:
        task = select_goal_task(operation.patch, previous, branch)
        candidate = apply_goal_patch(operation.patch, previous, task.current, previous=task.previous)
    except GoalPatchRejected as error:
        raise ConversationOperationConflict(f"goal patch commit rejected: {error.reason}") from error
    expected = admit_goal_maintenance(
        GoalMaintenanceInvocation(call_id=operation.call_id, arguments=operation.patch),
        trace=previous, current=task.current, candidate=candidate, verification_ref=operation.verification_ref,
    )
    if operation != expected:
        raise ConversationOperationConflict("goal snapshot differs from its version-bound patch")
