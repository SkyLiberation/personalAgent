"""Admit, dispatch and recover tool calls with explicit authorization boundaries."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from personal_agent.application.artifacts.models import ContentDigest
from personal_agent.capabilities.events import ToolExecution as Operation
from personal_agent.capabilities.tool_hooks import (
    ToolCompletion,
    ToolInvocation,
    ToolStages,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.contracts.tool_result import JSON_TOOL_RESULT
from personal_agent.kernel.prompt_registry import PromptCatalog

from .artifact_read_tool import offloaded_resources
from .control_tools import (
    ControlToolCall,
    ControlToolContext,
    ControlToolResult,
)
from .errors import ConversationOperationConflict
from .interaction_views import ApprovalRequest
from .journal import InMemoryInteractionJournal
from .mcp_approvals import MCPApprovalOperation, admit_mcp_approval
from .mcp_records import begin_mcp_write_dispatch
from .models import (
    OFFLOADED_OUTPUT_REFETCH,
    ActionObservation,
    CommittedUsage,
    DecisionFeedback,
    InteractionInput,
    InteractionTrace,
    MCPWriteDispatch,
    ToolCallInterval,
    ToolCallProposal,
    ToolRejection,
    TurnContextComposition,
)
from .resource_policy import ResourcePolicy
from .resource_projection import readable_resource_refs
from .session_tools import SessionTools
from .step_settlement import StepSettlement, TurnProgress
from .todo_tools import active_todo_item, todo_for_turn
from .tool_results import ToolResults
from .tool_scheduler import ActionResult, dispatch_action_batches
from .tool_step import ToolPresentation, ToolStepCall
from .turn_policy import TurnPolicy


@dataclass(frozen=True, slots=True)
class ApprovalRejection:
    action: ToolCallProposal
    feedback: DecisionFeedback
    started_at: datetime


@dataclass(frozen=True, slots=True)
class ToolExecution:
    journal: InMemoryInteractionJournal
    settlement: StepSettlement
    tools: SessionTools
    stages: ToolStages
    resources: ResourcePolicy
    prompts: PromptCatalog
    results: ToolResults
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
                reason_code="execution_restricted", message=self.prompts.render(
                    "conversation.execution_restriction.active", mode=", ".join(sorted(trace.execution_restrictions)))))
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
            required_repair=self.prompts.get("conversation.service.operation_repair").template,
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

    def approvals(
        self, trace: InteractionTrace, actions: tuple[ToolCallProposal, ...], origin: ModelToolOrigin,
        call_count: int, committed: frozenset[str],
    ) -> Iterator[ApprovalRequest | ApprovalRejection]:
        for action in actions:
            handler = self.tools.handlers.resolve(action.handler_key)
            if handler is None or handler.prepare_approval is None:
                continue
            started = datetime.now(UTC)
            feedback = self._dispatch_boundary(trace, action)
            if feedback is None:
                try:
                    if not self.approval_channel_open(trace):
                        raise PermissionError("当前任务没有可用的审批应答入口。")
                    request = handler.prepare_approval(
                        self._tool_step_call(action, trace, trace.source_platform, origin), trace,
                        call_count, action.action_id in committed, active_todo_item(todo_for_turn(trace, self.journal)))
                except (ValueError, PermissionError, ConversationOperationConflict) as error:
                    feedback = self._name_action_feedback(self._application_operation_feedback(action, error), actions)
                else:
                    yield request
                    return
            yield ApprovalRejection(action, feedback, started)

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
        track_dispatch: bool = False,
        batch_rejections: dict[str, DecisionFeedback],
        earlier_requests: tuple[ToolCallProposal, ...] = (),
    ) -> tuple[list[ActionResult], MCPApprovalOperation | None]:
        run_ref, source_platform = trace.turn_id, trace.source_platform
        todo_item = active_todo_item(todo_for_turn(self.journal.get(run_ref), self.journal)) if actions else None
        candidates: dict[str, MCPApprovalOperation] = {}
        denied: dict[str, ActionResult] = {}

        def reject(feedback: DecisionFeedback, started_at: datetime) -> None:
            named = self._name_action_feedback(feedback, actions)
            denied[feedback.action_id] = ActionResult.rejection(named, started_at, pending_intervals.get(feedback.action_id))

        for action in actions:
            started_at = datetime.now(UTC)
            feedback = self._admit(
                action,
                run_ref=run_ref,
                source_platform=source_platform,
                origin=origin,
                usage=usage,
                committed_action_ids=committed_action_ids,
                committed_inputs=committed_inputs, candidates=candidates,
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
                or not isinstance(action, ToolCallProposal)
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
                    policy.accept(self._tool_step_call(action, trace, source_platform, origin),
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
            limit=self.resources.parallelism, prompts=self.prompts,
            execute=lambda item: self._execute_one(item, run_ref, origin=origin),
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
                        message=self.prompts.get("conversation.dispatch.unsettled").template), datetime.now(UTC))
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
            message=self.prompts.render("conversation.service.duplicate_call_id", call_id=call_id),
            immutable_fields=("action_id", "kind"),
            required_repair=self.prompts.get("conversation.service.duplicate_call_repair").template)

    def _admit(
        self, action, *, run_ref, source_platform, origin: ModelToolOrigin, usage: CommittedUsage,
        committed_action_ids, committed_inputs, candidates,
    ):
        if isinstance(action, ToolCallProposal):
            feedback = self.tools.durable.permission_feedback(action, run_ref=run_ref)
            if feedback is not None:
                return feedback
        if action.action_id in committed_action_ids:
            return self._duplicate_call_feedback(action.action_id)
        if isinstance(action, ToolCallProposal):
            trace = self.journal.get(run_ref)
            if (feedback := self.tools.access_feedback(trace, action)) is not None:
                return feedback
            handler = self.tools.handlers.resolve(action.handler_key)
            if action.handler_key is not None and handler is None:
                return self._unavailable_tool_handler(action)
            if handler is not None and handler.prepare_approval is not None:
                _, denied = self.resources.allocate(trace, usage, (action,))
                return denied[0] if denied else self._unavailable_tool_handler(action)
            recorded_dispatch = next((item for item in trace.mcp_write_dispatches
                                      if item.action_id == action.action_id), None)
            if recorded_dispatch is not None:
                if recorded_dispatch.origin != origin:
                    return self._duplicate_call_feedback(action.action_id)
                return None
            if handler is None or not handler.local:
                feedback = self._validate_tool_call(self._tool_step_call(action, trace, source_platform, origin), trace, candidates)
                if feedback is not None:
                    return feedback
            if handler is not None and handler.admit is not None:
                return handler.admit(self._tool_step_call(action, trace, source_platform, origin))
        if isinstance(action, ToolCallProposal):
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
                    message=self.prompts.get("conversation.service.artifact_refetch").template,
                    immutable_fields=("action_id",),
                )
        return None

    @staticmethod
    def _tool_step_call(action: ToolCallProposal, trace: InteractionTrace, source_platform: str,
                        origin: ModelToolOrigin) -> ToolStepCall:
        return ToolStepCall(action, ExecutionScope(principal=trace.principal, turn_id=trace.turn_id,
                            session_id=trace.session_id, task_id=action.action_id), source_platform, origin)

    @staticmethod
    def _unavailable_tool_handler(action: ToolCallProposal) -> DecisionFeedback:
        return DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                                reason_code="capability_missing", message="原步骤声明的工具处理方式已不可用。",
                                immutable_fields=("action_id",), disposition="fail_closed")

    def _validate_tool_call(self, call: ToolStepCall, trace: InteractionTrace, candidates: dict[str, MCPApprovalOperation]) -> DecisionFeedback | None:
        action = call.action
        validation = self.tools.port.validate_interaction_call(
            action.tool_name,
            action.arguments,
            execution_scope=call.scope, origin=call.origin, source_platform=call.source_platform,
            expected_binding=action.binding,
        )
        if validation.status == "require_confirmation" or trace.mcp_approvals:
            approval = admit_mcp_approval(call, trace, validation, can_submit=(
                action.handler_key is None and self.tools.durable.policy(action.tool_name) is None
                and self.approval_channel_open(trace)))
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

    def _execute_one(
        self, action: ToolCallProposal, run_ref: str, *, origin: ModelToolOrigin, recovering: bool = False,
    ) -> ActionResult:
        trace = self.journal.get(run_ref)
        source_platform = trace.source_platform
        call = self._tool_step_call(action, trace, source_platform, origin)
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
        if handler is not None and handler.execute is not None:
            local = self.stages.invoke(
                lambda: ToolInvocation(Operation(execution_scope, action.action_id, action.tool_name), "local",
                                       json.dumps(action.arguments, ensure_ascii=False), action.binding),
                lambda: (handler.execute(call) if self.tools.allows(action.tool_name)
                         else self._unavailable_tool_handler(action).before_dispatch()),
                lambda reason: DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                                                reason_code="execution_restricted", message=reason).before_dispatch(),
                lambda event, output: ToolCompletion(
                    event, output.status if isinstance(output, ActionObservation) else "rejected", output.model_dump_json(),
                ),
            )
            if isinstance(local, ActionObservation):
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
        if (mcp_write or approval is not None) and not begin_mcp_write_dispatch(
            self.journal,
            execution_scope,
            MCPWriteDispatch(action_id=action.action_id, origin=origin, tool_name=action.tool_name,
                             request_digest=request_digest, binding=action.binding, read_only=action.read_only),
        ):
            return ActionResult(action.action_id, ActionObservation(
                kind="tool_result", action_id=action.action_id, capability_id=action.tool_name,
                status="unknown", evidence_eligible=False, execution_request_digest=request_digest,
                payload={"ok": False, "error_kind": "unknown", "dispatch_settled": False,
                         "error": self.prompts.get("mcp.write.unknown").template},
            ))
        grant = approval.dispatch_grant(call) if approval is not None else None
        result_contract = JSON_TOOL_RESULT
        result = durable.dispatch_rejection(trace, action.action_id) if durable is not None else None
        if result is None:
            result_contract = self.tools.port.interaction_result_contract(
                action.tool_name, expected_binding=action.binding,
            )
            current = self.journal.get(run_ref)
            result = self.tools.port.invoke_interaction(
                action.tool_name,
                action.arguments,
                execution_scope=execution_scope,
                tool_call_id=action.action_id,
                origin=origin,
                source_platform=source_platform,
                allowed_resource_refs=readable_resource_refs(current, self.journal),
                expected_binding=action.binding,
                accepted_request_digest=durable.accepted_digest(current, call) if durable is not None else None,
                **({"approval": grant} if grant is not None else {}),
            )
        execution_succeeded = result.get("ok") is True
        gateway_result_invalid = result.get("error_kind") == "invalid_result"
        if durable is not None and execution_succeeded:
            durable.record_success(execution_scope, action.action_id, result)
        presentation = (handler.present(call, result) if handler is not None and handler.present is not None
                        else ToolPresentation(result))
        result = presentation.payload
        succeeded = result.get("ok") is True
        fitted, result_view = self.results.prepare(
            result, capability_id=action.tool_name, execution_scope=execution_scope,
            contract=result_contract,
            fallback_data=presentation.fallback_data, text_prefix=presentation.text_prefix,
        )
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
