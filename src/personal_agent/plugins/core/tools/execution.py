"""Admit, dispatch and recover tool calls with explicit authorization boundaries."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from personal_agent.application.artifacts.models import ContentDigest
from personal_agent.application.conversation.artifact_read_tool import (
    offloaded_resources,
)
from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.approvals import ApprovalDenial, ApprovalService
from personal_agent.application.conversation.workspace_changes import WorkspaceChangeOperation
from personal_agent.application.conversation.mcp_approvals import (
    MCPApprovalOperation,
    admit_mcp_approval,
)
from personal_agent.application.conversation.mcp_records import MCP_WRITE_UNKNOWN_TEXT, begin_mcp_write_dispatch
from personal_agent.application.conversation.models import (
    OFFLOADED_OUTPUT_REFETCH,
    ActionObservation,
    CommittedUsage,
    DecisionFeedback,
    FinalMessage,
    InteractionInput,
    InteractionTrace,
    MCPWriteDispatch,
    ToolCallInterval,
    ToolCallProposal,
    ToolRejection,
    TurnContextComposition,
)
from personal_agent.application.conversation.ports import ConversationRevisionStore
from personal_agent.application.conversation.resource_policy import ResourcePolicy
from personal_agent.application.conversation.task_files import branch_resource_refs
from personal_agent.application.conversation.todo_tools import (
    active_todo_item,
    todo_for_turn,
)
from personal_agent.capabilities.events import ToolExecution as Operation
from personal_agent.capabilities.tool_hooks import (
    ToolCompletion,
    ToolInvocation,
    ToolStages,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.contracts.tool_result import JSON_TOOL_RESULT
from personal_agent.plugins.core.agent_loop.step_settlement import (
    StepSettlement,
    TurnProgress,
)
from personal_agent.plugins.core.agent_loop.turn_policy import TurnPolicy

from .control_tools import (
    ControlToolCall,
    ControlToolContext,
    ControlToolResult,
)
from .results import ToolResults
from .scheduler import DISPATCH_UNSETTLED_TEXT, ActionResult, dispatch_action_batches
from .session_tools import SessionTools
from .step import ToolPresentation, ToolStepCall
from personal_agent.application.conversation.context_materialization import SERVICE_ARTIFACT_REFETCH_TEXT
from personal_agent.application.conversation.execution_profile import EXECUTION_RESTRICTION_ACTIVE_TEXT

SERVICE_DUPLICATE_CALL_ID_TEXT = 'Call identity `{call_id}` is bound to an earlier committed operation. The duplicate did not execute.'

SERVICE_OPERATION_REPAIR = (
    'Explain why the operation did not start. Clarify missing business input with the user while '
    'preserving the original goal.'
)

APPROVAL_ERRORS = {
    'rejected': (
        'The user rejected this operation. Do not resubmit it or try another route unless the user '
        'changes their decision.'
    ),
    'never': 'Approval prompts are disabled. Operations requiring approval are rejected.',
    'cancelled': 'Approval was cancelled or expired. This operation did not run.',
    'unavailable': 'No approval channel is available. This operation did not run.',
}

SERVICE_DUPLICATE_CALL_REPAIR = (
    'Use the committed result first. If a new operation is necessary, issue a new valid call. '
    'The native tool protocol binds its identity.'
)


ApprovalOperation = MCPApprovalOperation | WorkspaceChangeOperation


@dataclass(frozen=True, slots=True)
class ToolExecution:
    journal: ConversationRevisionStore
    settlement: StepSettlement
    tools: SessionTools
    stages: ToolStages
    resources: ResourcePolicy
    results: ToolResults
    approval: ApprovalService | None
    approval_channel_open: Callable[[InteractionTrace], bool]
    policy: TurnPolicy

    def settle_control_tool(
        self, call: ControlToolCall, trace: InteractionTrace, composition: TurnContextComposition | None,
        *, step_no: int, committed_call_ids: frozenset[str], has_business_calls: bool,
    ) -> ControlToolResult:
        if call.call_id in committed_call_ids:
            return ControlToolResult(feedback=self._duplicate_call_feedback(call.call_id, action_name=call.name))
        handler = self.tools.handlers.resolve_control(call.handler_key)
        if handler is None:
            return ControlToolResult(feedback=DecisionFeedback(
                action_id=call.call_id, action_name=call.name, reason_code="capability_missing",
                message="原步骤声明的会话控制能力已不可用。", disposition="fail_closed",
            ))
        if not self.tools.allows(handler.definition.target_name) or not handler.available(trace):
            if handler.unavailable is not None:
                return ControlToolResult(feedback=handler.unavailable(call))
            return ControlToolResult(feedback=DecisionFeedback(action_id=call.call_id, action_name=call.name,
                reason_code="execution_restricted", message=EXECUTION_RESTRICTION_ACTIVE_TEXT.render(mode=", ".join(sorted(trace.execution_restrictions)))))
        context = ControlToolContext(
            trace=trace, composition=composition, step_no=step_no, has_business_calls=has_business_calls,
        )
        effect = self.stages.invoke(
            lambda: ToolInvocation(Operation(trace.turn_scope, call.call_id, call.name), "control",
                                   call.arguments.model_dump_json() if call.arguments is not None else "{}"),
            lambda: (handler.settle(call, context) if self.tools.allows(handler.definition.target_name)
                     else ControlToolResult(feedback=DecisionFeedback(
                         action_id=call.call_id, reason_code="capability_missing", message="控制工具已撤销。"))),
            lambda reason: ControlToolResult(feedback=DecisionFeedback(
                action_id=call.call_id, reason_code="execution_restricted", message=reason)),
            lambda event, outcome: ToolCompletion(event, "rejected" if outcome.feedback else "accepted"),
        )
        if effect.feedback is not None:
            return replace(effect, feedback=effect.feedback.model_copy(update={"action_name": call.name}))
        return effect

    def recover_accepted_requests(self, work: TurnProgress, trace: InteractionTrace) -> None:
        run_ref = trace.turn_id
        inputs, usage, execution_order = work.inputs, work.usage, work.execution_order
        observed = {
            item.action_id for item in inputs if isinstance(item, ActionObservation)
        }
        for accepted in trace.accepted_tool_requests:
            policy = self.tools.durable.recovery_policy(accepted)
            if accepted.origin.parent_call_id is not None:
                # A nested receipt belongs to the program. Never replay a program's
                # side effect or append an orphan provider tool result on recovery.
                if (accepted.unsettled(trace.dispatch_cancelled)
                        and policy.recover_observation(trace, accepted) is None
                        and accepted.can_read_existing):
                    self._execute_one(ToolCallProposal(
                        action_id=accepted.action_id, tool_name=accepted.tool_name, binding=accepted.binding,
                        arguments=accepted.arguments.model_dump(mode="json"),
                    ), run_ref, origin=accepted.origin, recovering=True)
                continue
            was_observed = accepted.action_id in observed
            if was_observed and not accepted.unsettled(trace.dispatch_cancelled):
                continue
            observation = policy.recover_observation(trace, accepted)
            if observation is None:
                action = ToolCallProposal(
                    action_id=accepted.action_id,
                    tool_name=accepted.tool_name,
                    arguments=accepted.arguments.model_dump(mode="json"),
                    binding=accepted.binding,
                )
                result = self._execute_one(
                    action,
                    run_ref,
                    origin=accepted.origin, recovering=True,
                )
                observation = result.interaction_input.model_copy(
                    update={"todo_item": accepted.todo_item}
                )
            if was_observed:
                # The prior snapshot retains the unknown observation. The current
                # projection replaces it with this same action's reconciled fact.
                index = next(index for index, item in enumerate(inputs)
                             if isinstance(item, ActionObservation)
                             and item.action_id == accepted.action_id)
                inputs[index] = observation
            else:
                inputs.append(observation)
            observed.add(accepted.action_id)
            if accepted.action_id not in execution_order:
                execution_order.append(accepted.action_id)
            if not was_observed:
                usage = usage.after_tool()
            self.settlement.append_artifact_sources(run_ref, inputs)

            def settle_recovered(latest: InteractionTrace) -> InteractionTrace:
                decision = latest.require_tool_decision(accepted.origin, accepted.action_id)
                intervals = tuple(item.settle(datetime.now(UTC)) for item in decision.tool_intervals
                                  if item.call_id == accepted.action_id and item.settled_at is None)
                return latest.model_copy(update={
                    "revision": latest.revision + 1,
                    "inputs": tuple(inputs),
                    "usage": usage,
                    "execution_order": tuple(execution_order),
                    "model_decisions": latest.decisions_with_tool_intervals(accepted.origin, intervals),
                })

            self.journal.update(
                accepted.execution_scope,
                settle_recovered,
            )
        self.settlement.append_artifact_sources(run_ref, inputs)
        work.usage = usage

    def _application_operation_feedback(self, action, error):
        return DecisionFeedback(
            action_id=action.action_id,
            reason_code="application_operation_rejected",
            message=str(error),
            immutable_fields=("action_id", "tool_name"),
            required_repair=SERVICE_OPERATION_REPAIR,
            disposition="fail_closed",
        )

    @staticmethod
    def _action_name(action: ToolCallProposal) -> str:
        return action.tool_name

    @classmethod
    def _name_action_feedback(cls, feedback, actions):
        if feedback.action_name:
            return feedback
        action = next(
            (
                candidate
                for candidate in actions
                if candidate.action_id == feedback.action_id
            ),
            None,
        )
        if action is None:
            return feedback
        return feedback.model_copy(update={"action_name": cls._action_name(action)})

    def _dispatch_boundary(self, trace: InteractionTrace, action: ToolCallProposal) -> DecisionFeedback | None:
        return self.policy.dispatch_feedback(trace, action) or self.tools.dispatch_feedback(trace, action)

    @staticmethod
    def dispatch_digests(trace: InteractionTrace, origin: ModelToolOrigin) -> dict[str, ContentDigest]:
        return {item.action_id: item.request_digest for item in trace.mcp_write_dispatches if item.origin == origin}

    def _approval_denial(self, trace: InteractionTrace, action: ToolCallProposal) -> DecisionFeedback | None:
        outcome = self.approval.policy(trace, self.approval_channel_open) if self.approval else "unavailable"
        return self._denied(action, outcome, policy=True) if outcome else None

    def _denied(self, action: ToolCallProposal, outcome: ApprovalDenial, *, policy: bool = False) -> DecisionFeedback:
        reason = "never" if policy and outcome == "rejected" else outcome
        return DecisionFeedback(
            action_id=action.action_id, action_name=action.tool_name,
            reason_code=f"approval_{outcome}", disposition="fail_closed",
            message=APPROVAL_ERRORS[reason],
        )

    def execute_actions(
        self,
        actions: tuple[ToolCallProposal, ...],
        *,
        trace: InteractionTrace,
        origin: ModelToolOrigin,
        usage: CommittedUsage,
        committed_action_ids: frozenset[str],
        committed_inputs: tuple[InteractionInput, ...],
        pending_intervals: dict[str, ToolCallInterval],
        persist_result: Callable[[ActionResult, ToolCallInterval], None],
        call_count: int,
        track_dispatch: bool = False,
        batch_rejections: dict[str, DecisionFeedback],
        earlier_requests: tuple[ToolCallProposal, ...] = (),
    ) -> tuple[list[ActionResult], ApprovalOperation | None]:
        run_ref = trace.turn_id
        todo_item = active_todo_item(todo_for_turn(self.journal.get(run_ref), self.journal)) if actions else None
        candidates: dict[str, ApprovalOperation] = {}
        denied: dict[str, ActionResult] = {}

        def reject(feedback: DecisionFeedback, started_at: datetime) -> None:
            named = self._name_action_feedback(feedback, actions)
            denied[feedback.action_id] = ActionResult.rejection(named, started_at, pending_intervals.get(feedback.action_id))

        for action in actions:
            started_at = datetime.now(UTC)
            feedback = self._admit(
                action,
                run_ref=run_ref,
                origin=origin,
                usage=usage,
                committed_action_ids=committed_action_ids,
                committed_inputs=committed_inputs, candidates=candidates, call_count=call_count,
            )
            if feedback is not None:
                reject(feedback, started_at)
        batch_check_started = datetime.now(UTC)
        for action in actions:
            if action.action_id not in denied and action.action_id in batch_rejections:
                reject(batch_rejections[action.action_id], batch_check_started)
        first_safe_request = {self._step_request_digest(action): action.action_id
                              for action in earlier_requests if action.deduplicate}
        for action in actions:
            if (
                action.action_id in denied
                or not action.deduplicate
            ):
                continue
            duplicate_check_started = datetime.now(UTC)
            request_digest = self._step_request_digest(action)
            first_action_id = first_safe_request.setdefault(
                request_digest,
                action.action_id,
            )
            if first_action_id == action.action_id:
                continue
            reject(DecisionFeedback(
                action_id=action.action_id,
                action_name=f"{action.tool_name}:{request_digest[:12]}",
                reason_code="duplicate_action_request",
                message=(
                    f"Action {first_action_id!r} already contains this exact safe "
                    "request in the same proposal. Both calls would run without an "
                    "intermediate observation."
                ),
                repairable_fields=("tool_name", "arguments"),
                immutable_fields=("action_id",),
                required_repair=(
                    "Keep one exact request, observe its result, and only propose a "
                    "different follow-up if that observation makes it necessary."
                ),
            ), duplicate_check_started)
        accepted = [action for action in actions if action.action_id not in denied]
        allocation_started = datetime.now(UTC)
        runnable, rejected_actions = self.resources.allocate(self.journal.get(run_ref), usage, accepted)
        for feedback in rejected_actions:
            reject(feedback, allocation_started)
        scope = trace.turn_scope

        def accept_group(group: list[ToolCallProposal], active: tuple[str, ...]) -> dict[str, ToolCallInterval]:
            trace = self.journal.get(run_ref)
            accepted: dict[str, ToolCallInterval] = {}
            direct: list[ToolCallInterval] = []
            started_at = datetime.now(UTC)
            for action in group:
                if (feedback := self._dispatch_boundary(trace, action)) is not None:
                    reject(feedback, started_at)
                    continue
                handler = self.tools.handlers.resolve(action.handler_key)
                policy = self.tools.durable.policy(action.tool_name)
                interval = pending_intervals.get(action.action_id) or ToolCallInterval(
                    call_id=action.action_id, started_at=started_at, accepted=True,
                    dispatch_protection="may_have_dispatched" if policy is None and track_dispatch
                        and not action.read_only and action.binding.remote_name is None else "none",
                    local_handler=handler is not None and handler.local,
                    tool_name=action.tool_name, tool_binding=action.binding,
                )
                if policy is not None:
                    policy.accept(ToolStepCall.bind(action, trace, origin),
                                  todo_item=todo_item, interval=interval)
                elif action.action_id not in pending_intervals:
                    direct.append(interval)
                accepted[action.action_id] = interval
            batch = ((*active, *accepted),) if accepted and len(active) + len(accepted) > 1 else ()
            if direct or batch:
                self.journal.update(
                    scope,
                    lambda current: current.model_copy(update={
                        "revision": current.revision + 1,
                        "model_decisions": current.decisions_with_tool_intervals(origin, tuple(direct)),
                        "concurrent_batches": (*current.concurrent_batches, *batch),
                    }),
                )
            return accepted

        def settle(action: ToolCallProposal, result: ActionResult, interval: ToolCallInterval) -> None:
            if (self.tools.programs and action.handler_key == self.tools.programs.key
                    and self.journal.get(run_ref).final_message is not None):
                # Web stop already closed this program's interval in the vote transaction.
                return
            if isinstance(result.interaction_input, ActionObservation):
                result = replace(result, interaction_input=result.interaction_input.model_copy(update={
                    "todo_item": todo_item, "planning_safe_at_dispatch": action.planning_safe,
                }))
            persist_result(result, interval.settle(datetime.now(UTC)))

        pending = None
        for index, action in enumerate(runnable):
            if action.action_id not in candidates:
                continue
            if (feedback := self._dispatch_boundary(self.journal.get(run_ref), action)) is not None:
                reject(feedback, datetime.now(UTC))
                continue
            pending = candidates[action.action_id]
            runnable = runnable[:index]
            break
        dispatch_action_batches(
            [item for item in runnable if item.action_id not in denied],
            limit=self.resources.parallelism, execute=lambda item: self._execute_one(item, run_ref, origin=origin),
            accept_group=accept_group, settle=settle, reject=reject,
        )
        if pending is not None:
            current = self.journal.get(run_ref)
            if current.has_unsettled_mcp_writes or any(
                isinstance(item, ActionObservation) and item.payload.get("dispatch_settled") is False
                for item in current.inputs[current.require_tool_decision(origin, pending.request_id).input_start:]
            ):
                pause_index = next(i for i, item in enumerate(actions) if item.action_id == pending.request_id)
                for action in actions[pause_index:]:
                    reject(DecisionFeedback(action_id=action.action_id, reason_code="prior_dispatch_unsettled",
                        message=DISPATCH_UNSETTLED_TEXT), datetime.now(UTC))
                pending = None
            else:
                pause_index = next(i for i, action in enumerate(actions) if action.action_id == pending.request_id)
                actions = actions[:pause_index]
        return [denied[call.action_id] for call in actions if call.action_id in denied], pending

    @staticmethod
    def _step_request_digest(action: ToolCallProposal) -> str:
        return canonical_digest({"tool_name": action.tool_name, "binding": action.binding.model_dump(mode="json"),
                                 "arguments": action.arguments})

    @staticmethod
    def committed_call_ids(trace: InteractionTrace) -> frozenset[str]:
        return frozenset((*trace.execution_order, *(item.action_id for item in trace.accepted_tool_requests),
            *(item.call_id for decision in trace.responded_steps if decision.step_no < trace.current_step_no
              for item in decision.dispositions)))

    def _duplicate_call_feedback(self, call_id: str, *, action_name: str = "") -> DecisionFeedback:
        return DecisionFeedback(action_id=call_id, action_name=action_name, reason_code="duplicate_action_id",
            message=SERVICE_DUPLICATE_CALL_ID_TEXT.format(call_id=call_id),
            immutable_fields=("action_id", "kind"),
            required_repair=SERVICE_DUPLICATE_CALL_REPAIR)

    def _admit(
        self, action: ToolCallProposal, *, run_ref: str, origin: ModelToolOrigin, usage: CommittedUsage,
        committed_action_ids: frozenset[str], committed_inputs: tuple[InteractionInput, ...],
        candidates: dict[str, ApprovalOperation], call_count: int = 1,
    ) -> DecisionFeedback | None:
        feedback = self.tools.durable.permission_feedback(action, run_ref=run_ref)
        if feedback is not None:
            return feedback
        if action.action_id in committed_action_ids:
            return self._duplicate_call_feedback(action.action_id)
        trace = self.journal.get(run_ref)
        if (feedback := self.tools.access_feedback(trace, action)) is not None:
            return feedback
        handler = self.tools.handlers.resolve(action.handler_key)
        if action.handler_key is not None and handler is None:
            return self._unavailable_tool_handler(action)
        if handler is not None and handler.prepare_approval is not None:
            if (feedback := self._approval_denial(trace, action)) is not None:
                return feedback
            try:
                candidates[action.action_id] = handler.prepare_approval(
                    ToolStepCall.bind(action, trace, origin), trace, call_count,
                    active_todo_item(todo_for_turn(trace, self.journal)),
                )
            except (ValueError, PermissionError, ConversationOperationConflict) as error:
                return self._application_operation_feedback(action, error)
            return None
        recorded_dispatch = next((item for item in trace.mcp_write_dispatches
                                  if item.action_id == action.action_id), None)
        if recorded_dispatch is not None:
            if recorded_dispatch.origin != origin:
                return self._duplicate_call_feedback(action.action_id)
            return None
        call = ToolStepCall.bind(action, trace, origin)
        if handler is None or not handler.local:
            feedback = self._validate_tool_call(call, trace, candidates)
            if feedback is not None:
                return feedback
        if handler is not None and handler.admit is not None:
            return handler.admit(call)
        offloaded = offloaded_resources(committed_inputs)
        request_digest = canonical_digest({
            "tool_name": action.tool_name,
            "arguments": action.arguments,
        })
        if any(
            capability_id == action.tool_name and prior_digest == request_digest
            for capability_id, prior_digest, _ in offloaded.values()
        ):
            return DecisionFeedback(
                action_id=action.action_id,
                reason_code=OFFLOADED_OUTPUT_REFETCH,
                message=SERVICE_ARTIFACT_REFETCH_TEXT,
                immutable_fields=("action_id",),
            )
        return None

    @staticmethod
    def _unavailable_tool_handler(action: ToolCallProposal) -> DecisionFeedback:
        return DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                                reason_code="capability_missing", message="原步骤声明的工具处理方式已不可用。",
                                immutable_fields=("action_id",), disposition="fail_closed")

    def _validate_tool_call(self, call: ToolStepCall, trace: InteractionTrace, candidates: dict[str, ApprovalOperation]) -> DecisionFeedback | None:
        action = call.action
        validation = self.tools.port.validate_interaction_call(call.request())
        if validation.status == "require_confirmation" or trace.mcp_approvals:
            if validation.status == "require_confirmation" and (feedback := self._approval_denial(trace, action)):
                return feedback
            approval = admit_mcp_approval(
                call, trace, validation,
                can_submit=action.handler_key is None and self.tools.durable.policy(action.tool_name) is None,
            )
            if isinstance(approval, MCPApprovalOperation):
                candidates[action.action_id] = approval
                return None
            if approval is not None or validation.status == "require_confirmation":
                return approval
        if validation.status == "permission_denied":
            return DecisionFeedback(action_id=action.action_id, reason_code=validation.status,
                                    message=validation.message, disposition="fail_closed")
        if validation.status != "accepted":
            return DecisionFeedback(
                action_id=action.action_id,
                reason_code=validation.status,
                message=validation.message,
                repairable_fields=(
                    ("tool_name", "arguments")
                    if validation.status == "capability_missing"
                    else ("arguments",)
                ),
                immutable_fields=(
                    ("action_id",)
                    if validation.status == "capability_missing"
                    else ("action_id", "tool_name")
                ),
                required_repair=(
                    "Choose an available tool or explain the capability limitation."
                    if validation.status == "capability_missing"
                    else "Revise only the arguments to satisfy the declared tool schema."
                ),
            )
        return None

    def invoke_binding(
        self, call: ToolStepCall, *, deadline: float, before_write: Callable[[], None],
    ) -> ActionObservation | DecisionFeedback:
        """One program operation, with the same admission, durable policy and gateway as a native call."""
        action, origin = call.action, call.origin
        trace = self.journal.get(call.scope.turn_id)
        candidates: dict[str, ApprovalOperation] = {}
        rejected = self._dispatch_boundary(trace, action) or self.tools.batch_rejections((action,)).get(action.action_id)
        if rejected is None:
            rejected = self._admit(
                action, run_ref=trace.turn_id, origin=origin, usage=trace.usage, committed_action_ids=frozenset(),
                committed_inputs=trace.inputs, candidates=candidates,
            )
        if rejected is not None:
            return rejected
        if candidates:
            if self.approval is None:
                return self._denied(action, "unavailable")
            candidate = candidates[action.action_id]
            outcome = self.approval.wait(candidate, deadline, self.approval_channel_open)
            trace = self.journal.get(trace.turn_id)
            if outcome != "allowed-once":
                return self._denied(action, outcome)
            if (feedback := self._dispatch_boundary(trace, action)) is not None:
                return feedback
            if isinstance(candidate, MCPApprovalOperation):
                # Recheck the original policy and stable tool binding after the user wait.
                if (feedback := self._validate_tool_call(call, trace, {})) is not None:
                    return feedback
        policy = self.tools.durable.policy(action.tool_name)
        if policy is not None:
            _, denied = self.resources.allocate(trace, trace.usage, [action])
            if denied:
                return denied[0]
        if candidates or not action.read_only or policy is not None:
            before_write()
        if policy is not None:
            policy.accept(call, todo_item=active_todo_item(todo_for_turn(trace, self.journal)),
                          interval=ToolCallInterval(call_id=action.action_id, started_at=datetime.now(UTC),
                                                    accepted=True, tool_name=action.tool_name, tool_binding=action.binding))
        return self._execute_one(action, trace.turn_id, origin=origin, deadline=deadline).interaction_input

    def _execute_one(
        self, action: ToolCallProposal, run_ref: str, *, origin: ModelToolOrigin, recovering: bool = False,
        deadline: float | None = None,
    ) -> ActionResult:
        trace = self.journal.get(run_ref)
        call = ToolStepCall.bind(action, trace, origin)
        execution_scope = call.scope
        trace.require_tool_decision(origin, action.action_id)
        durable = self.tools.durable.policy(action.tool_name)
        feedback = self._dispatch_boundary(trace, action)
        if feedback is not None and not (
            recovering and durable is not None and durable.can_read_existing_execution(trace, action.action_id)
        ):
            accepted = trace.accepted_request(action.action_id)
            return ActionResult(action.action_id, ActionObservation(kind="tool_result",
                action_id=action.action_id, capability_id=action.tool_name, status="cancelled",
                execution_request_digest=accepted.request_digest if accepted is not None else None,
                evidence_eligible=False, payload={"ok": False, "error": feedback.message},
                tool_rejection=ToolRejection(phase="before_dispatch", scope="call", call_ids=(action.action_id,))))
        handler = self.tools.handlers.resolve(action.handler_key)
        if action.handler_key is not None and handler is None:
            return ActionResult(action.action_id, self._unavailable_tool_handler(action).before_dispatch())
        programs = self.tools.programs
        is_program = programs is not None and action.handler_key == programs.key and action.tool_name == programs.name
        if is_program or (handler is not None and handler.execute is not None):
            def execute_local():
                if not self.tools.allows(action.tool_name):
                    return self._unavailable_tool_handler(action).before_dispatch()
                if is_program:
                    return programs.execute(call, self)
                return handler.execute(call)

            local = self.stages.invoke(
                lambda: ToolInvocation(Operation(execution_scope, action.action_id, action.tool_name), "local",
                                       json.dumps(action.arguments, ensure_ascii=False), action.binding),
                execute_local,
                lambda reason: DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                                                reason_code="execution_restricted", message=reason).before_dispatch(),
                lambda event, output: ToolCompletion(
                    event, output.status if isinstance(output, ActionObservation) else "rejected", output.model_dump_json(),
                ) if not isinstance(output, (ControlToolCall, FinalMessage)) else ToolCompletion(
                    event, "control",
                ),
            )
            if isinstance(local, ActionObservation) and origin.parent_call_id is None:
                fitted, _ = self.results.prepare(
                    local.payload, capability_id=action.tool_name, execution_scope=execution_scope,
                    contract=JSON_TOOL_RESULT,
                )
                if fitted is not local.payload:
                    local = local.model_copy(update={"payload": fitted})
            return ActionResult(action.action_id, local)
        request_digest = canonical_digest({"tool_name": action.tool_name, "arguments": action.arguments})
        mcp_write = (
            action.binding.remote_name is not None and not action.read_only
        )
        approval = next((item for item in trace.mcp_approvals if item.request_id == action.action_id), None)
        if origin.parent_call_id is None and (mcp_write or approval is not None) and not begin_mcp_write_dispatch(
            self.journal,
            execution_scope,
            MCPWriteDispatch(action_id=action.action_id, origin=origin, tool_name=action.tool_name,
                             request_digest=request_digest, binding=action.binding, read_only=action.read_only),
        ):
            return ActionResult(action.action_id, ActionObservation(
                kind="tool_result", action_id=action.action_id, capability_id=action.tool_name,
                status="unknown", evidence_eligible=False, execution_request_digest=request_digest,
                payload={"ok": False, "error_kind": "unknown", "dispatch_settled": False,
                         "error": MCP_WRITE_UNKNOWN_TEXT},
            ))
        grant = approval.dispatch_grant(call) if approval is not None else None
        result_contract = JSON_TOOL_RESULT
        result = durable.dispatch_rejection(trace, action.action_id) if durable is not None else None
        if result is None:
            current = self.journal.get(run_ref)
            dispatched = self.tools.port.invoke_interaction(
                replace(call.request(), deadline=deadline), allowed_resource_refs=branch_resource_refs(current, self.journal),
                accepted_request_digest=durable.accepted_digest(current, call) if durable is not None else None,
                approval=grant,
            )
            result, result_contract = dispatched.payload, dispatched.contract
        execution_succeeded = result.get("ok") is True
        gateway_result_invalid = result.get("error_kind") == "invalid_result"
        if durable is not None and execution_succeeded:
            durable.record_success(execution_scope, action.action_id, result)
        presentation = (handler.present(call, result) if handler is not None and handler.present is not None
                        else ToolPresentation(result))
        result = presentation.payload
        succeeded = result.get("ok") is True
        if origin.parent_call_id is None:
            fitted, result_view = self.results.prepare(
                result, capability_id=action.tool_name, execution_scope=execution_scope, contract=result_contract,
                fallback_data=presentation.fallback_data, text_prefix=presentation.text_prefix,
            )
        else:
            fitted, result_view = result, None
        status = "succeeded" if succeeded else "unknown" if result.get("error_kind") == "unknown" else "failed"
        if status == "unknown" and (mcp_write or grant is not None):
            fitted["dispatch_settled"] = False
        if durable is not None and not succeeded:
            execution = self.journal.get(run_ref).accepted_request(action.action_id)
            if execution is not None and execution.receipt_unknown:
                status = "unknown"
        result_rejected = (gateway_result_invalid
                           or (result_view is not None and result_view.presentation_error is not None))
        observation = ActionObservation(
            kind="tool_result",
            action_id=action.action_id,
            capability_id=action.tool_name,
            status=status,
            execution_request_digest=request_digest,
            skill_scripts=presentation.skill_scripts,
            evidence_eligible=status != "unknown" and not (result_view and result_view.presentation_error),
            payload=fitted,
            result_view=result_view,
            tool_rejection=(ToolRejection(phase="after_result", scope="call", call_ids=(action.action_id,))
                            if result_rejected else None),
            consumed_notice=presentation.consumed_notice if not (result_view and result_view.presentation_error) else None,
        )
        if durable is not None and not execution_succeeded:
            durable.record_failure(execution_scope, observation)
        return ActionResult(action.action_id, observation)
