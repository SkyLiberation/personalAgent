from __future__ import annotations

from personal_agent.kernel.contracts.answer_result import ConversationAnswerSegment
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
from collections.abc import Callable
import logging
from typing import Any, Literal

from pydantic import BaseModel, JsonValue

from personal_agent.capabilities.contracts.model import (
    ModelInvocationUnavailable,
    ModelCapacityRefused,
    ModelRuntimeFeedback,
    ModelToolExchange,
    ModelUserHistoryMessage,
    StructuredOutputFailure,
    StructuredModelClient,
    StructuredModelRequest,
    sealed_context_projection_ref,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.application.retrieval_experiment.models import (
    PublishedExperimentResult, RetrievalDeployment,
)
from personal_agent.application.bash_execution.models import BashExecutionAuthorization
from personal_agent.application.artifacts.models import ArtifactResourceItem
from personal_agent.application.retrieval_experiment.delivery import DeliveryIncomplete
from .research_delivery import ResearchExperimentCompletionUseCase
from .artifact_sources import input_resource_refs, trace_resource_refs
from .analysis_tasks import analysis_traces, task_message_indices, task_observations, task_traces
from .resource_projection import readable_resource_refs
from .model_history import (
    LoopFeedbackProvider, LoopHistoryInput, LoopHistoryReader, add_loop_feedback,
    prior_analysis_turns, recorded_history_artifact_refs, update_decisions,
)
from .request_hooks import ContextHooksFactory, ConversationContextHooks, LoopDecisionProjection
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import (
    ExecutionScope,
    AuthenticatedPrincipal,
)
from personal_agent.kernel.contracts.tool import ConversationToolProfile
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.contracts.tool_result import JSON_TOOL_RESULT, ToolResultContract, ToolResultView
from personal_agent.kernel.observability import PolicyDecisionRecorder
from personal_agent.kernel.contracts.policy import PolicyDecisionEvent
from personal_agent.kernel.logging_utils import log_event

from .tool_results import prepare_tool_result
from .context_materialization import materialize_interaction_inputs
from .interaction_projection import project_interaction_inputs, render_interaction_input, user_turn_attachments
from .interaction_prompt import build_interaction_system_prompt
from .budget import ConversationBudget, deadline_elapsed, execution_budget
from .turn_timing import TurnTiming
from .session_goal import GoalRoundSource, SessionGoalService
from .execution_records import begin_mcp_write_dispatch
from .model_invocations import ConversationModelInvocations, InMemoryModelInvocationOriginals, ModelInvocationOriginals
from .bash_authorization import require_bash_authorization
from .answer_results import DirectAnswerResult
from .artifact_read_tool import offloaded_resources
from .skill_tool import SkillToolContribution
from .tool_step import ToolPresentation, ToolStep, ToolStepCall, ToolStepHandlerFactory
from .durable_tools import ConversationDurableTools
from .deferred_runtime import DeferredConversation, DeferredStep, parent_task
from .deferred_controls import AWAIT_RESULTS, DEFERRED_CONTROLS
from personal_agent.kernel.contracts.answer_result import AnswerProtocolVersion, AnswerResultConfig
from .control_tools import ControlToolCall, ControlToolContext, ControlToolResult
from .model_actions import (
    DecodedToolBatch,
    build_model_action_definitions,
    pair_native_argument_failures,
    project_test_mode_tools,
    provider_action_feedback,
    decode_model_action_invocations,
    model_visible_capability_policy,
)
from .errors import (
    ConversationDeferredPending,
    ConversationFailureStage,
    ConversationInputError,
    ConversationOperationConflict,
    ConversationOperationNotFound,
    ConversationFailure,
    ConversationTurnPending,
    ConversationTurnBlocked,
    ConversationSteeringPending,
    ConversationWriterBusy,
)
from .workspace_changes import (
    Decision as WorkspaceDecision, WorkspaceChangeConfirmation,
    WorkspaceChangeOperation, WorkspaceChangeReceipt, WorkspaceChangeService,
)
from .journal import (
    InMemoryInteractionJournal,
)
from .models import (
    TurnSteeringRequest,
    OFFLOADED_OUTPUT_REFETCH,
    ModelCallDisposition,
    ActionObservation,
    ArtifactSourceInput,
    CommittedUsage,
    ConversationInteractionMode,
    ConversationHistoryTurn,
    ConversationMessage,
    ConversationSessionSummary,
    ConversationTurnView,
    ConversationWorkingPlan,
    DecisionFeedback,
    EffectiveCapabilities,
    EffectiveToolCapability,
    FinalMessage,
    AnswerResultInvocation,
    SubmittedFinal,
    InteractionTrace,
    ConversationEvent,
    StepEndEvent,
    TurnStartEvent,
    UserMessageEvent,
    InteractionInput,
    LoopBudgetPolicy,
    MCPWriteDispatch,
    SessionId,
    ToolCallProposal,
    ToolCallInterval,
    TurnContextComposition,
)
from .ports import (
    InteractionArtifactPort,
    InteractionToolPort,
)
from .working_plan import (
    plan_result_delivered,
    active_working_plan_step_id,
    complete_working_plan,
    render_working_plan_recovery,
    required_plan_review_feedback,
)


_LOGGER = logging.getLogger(__name__)

ConversationEventListener = Callable[[ConversationEvent], None]

@dataclass(frozen=True, slots=True)
class _ActionResult:
    action_id: str
    interaction_input: ActionObservation | DecisionFeedback
    interval: ToolCallInterval | None = None
    local_handler: bool = False

    @classmethod
    def rejection(cls, feedback: DecisionFeedback, started_at: datetime) -> "_ActionResult":
        interval = ToolCallInterval(call_id=feedback.action_id, started_at=started_at, settled_at=datetime.now(UTC))
        return cls(feedback.action_id, feedback, interval)


def submitted_turn_id(
    principal: AuthenticatedPrincipal, session_id: str, client_request_id: str,
) -> str:
    identity = json.dumps(
        [principal.tenant_id, principal.user_id, session_id, client_request_id], separators=(",", ":"),
    )
    return f"turn_{sha256(identity.encode('utf-8')).hexdigest()[:24]}"


class ConversationService:
    """Canonical non-durable ReAct loop for an ordinary user interaction."""

    def __init__(
        self,
        model_client: StructuredModelClient | None,
        *,
        tool_handlers_factory: ToolStepHandlerFactory,
        durable_tools: ConversationDurableTools,
        deferred: DeferredConversation | None = None,
        tool_access: Callable[[InteractionTrace, str, dict | None], bool] | None = None,
        runtime_checkpoint: Callable[[InteractionTrace], None] | None = None,
        session_goals: SessionGoalService | None = None,
        user_waiting: Callable[[AuthenticatedPrincipal, SessionId], bool] | None = None,
        tool_port: InteractionToolPort | None = None,
        artifact_port: InteractionArtifactPort | None = None,
        workspace_changes: WorkspaceChangeService | None = None,
        budget: ConversationBudget | None = None,
        journal: InMemoryInteractionJournal | None = None,
        model_originals: ModelInvocationOriginals | None = None,
        action_diagnostics_reveal_field_names: bool = False,
        policy_decisions: PolicyDecisionRecorder | None = None,
        experiment_deployment: RetrievalDeployment | None = None,
        experiment_model_capacity_valid: bool = False,
        experiment_completion: ResearchExperimentCompletionUseCase | None = None,
        bash_authorization: BashExecutionAuthorization | None = None,
        answer_result: DirectAnswerResult | None = None,
        tool_profile: ConversationToolProfile = ConversationToolProfile(),
        skill_tools: SkillToolContribution | None = None,
        context_hooks_factory: ContextHooksFactory | None = None,
        session_event_listeners: tuple[ConversationEventListener, ...] = (),
        prompts: PromptCatalog = DEFAULT_PROMPTS,
    ) -> None:
        if (journal is None) != (model_originals is None):
            raise ValueError("Conversation Journal and model originals must be configured together")
        self._model_client = model_client
        self._prompts = prompts
        self._policy_decisions = policy_decisions or PolicyDecisionRecorder()
        self._tool_port = tool_port
        self._tool_profile = tool_profile
        self._skill_tools = skill_tools
        self._artifact_port = artifact_port
        self._experiment_deployment = experiment_deployment
        self._experiment_model_capacity_valid = experiment_model_capacity_valid
        self._experiment_completion = experiment_completion
        self._bash_authorization = bash_authorization
        self._answer_result = (
            replace(answer_result, prompts=prompts) if answer_result is not None
            else DirectAnswerResult(AnswerResultConfig(), prompts=prompts)
        )
        self._session_event_listeners = session_event_listeners
        self._loop_feedback_providers: tuple[LoopFeedbackProvider, ...] = ()
        self._workspace_changes = workspace_changes
        self._action_diagnostics_reveal_field_names = (
            action_diagnostics_reveal_field_names
        )
        self._journal = journal or InMemoryInteractionJournal()
        self._durable_tools = durable_tools
        self._deferred = deferred
        self._tool_access = tool_access
        self._runtime_checkpoint = runtime_checkpoint
        self._session_goals = session_goals
        self._user_waiting = user_waiting
        self._model_invocations = ConversationModelInvocations(
            self._journal, model_originals if model_originals is not None else InMemoryModelInvocationOriginals(),
        )
        if budget is not None and (budget.journal is not self._journal
                                   or budget.bash_authorization != bash_authorization):
            raise ValueError("预算治理必须使用本对话的 Journal 和 Bash 授权")
        self._budget = budget or ConversationBudget(LoopBudgetPolicy(), self._journal, bash_authorization)
        self._context_hooks = context_hooks_factory(
            generate=lambda request, run_ref: self._generate_model(request, run_ref=run_ref, usage=self._journal.get(run_ref).usage),
            record_usage=self._record_model_usage,
        ) if context_hooks_factory is not None else ConversationContextHooks()
        self._tool_handlers = tool_handlers_factory(
            lambda call: self._effective_capabilities(run_ref=call.scope.turn_id, source_platform=call.source_platform),
            self._context_hooks.validate_history_resource,
        )

    def respond(
        self,
        *,
        session_id: SessionId,
        principal: AuthenticatedPrincipal,
        source_platform: str = "web",
        message: ConversationMessage | None = None,
        turn_id: str | None = None,
        client_request_id: str | None = None,
        create_session: bool | None = False,
        interaction_mode: ConversationInteractionMode = "default",
        input_artifact_refs: tuple[ResourceRef, ...] = (),
        on_registered: Callable[[str], None] | None = None,
        on_turn_stopping: Callable[[], None] | None = None,
    ) -> ConversationTurnView:
        return self._respond(
            session_id=session_id, principal=principal, source_platform=source_platform, message=message,
            turn_id=turn_id, client_request_id=client_request_id, create_session=create_session,
            input_artifact_refs=input_artifact_refs, on_registered=on_registered, on_turn_stopping=on_turn_stopping,
        )

    def _goal_gate(self, trace: InteractionTrace) -> Literal["active", "wrapup", "superseded"]:
        source = trace.goal_round
        if source is None:
            return "active"
        if self._session_goals is None or trace.source_platform != "web":
            return "superseded"
        if self._session_goals.round_is_current(trace.principal, trace.session_id, source):
            if self._user_waiting is not None and self._user_waiting(trace.principal, trace.session_id):
                return "superseded"
            return "active"
        if self._session_goals.wrapup_allowed(trace.principal, trace.session_id, source, trace.turn_id):
            return "wrapup"
        return "superseded"

    def continue_session_goal(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> bool:
        """Enter one new hosted turn only after its frozen predecessor has released the session."""
        if self._session_goals is None or session_id.startswith("child_"):
            raise PermissionError("此会话未装配 Goal 续轮")
        with self._journal.exclusive_session(principal=principal, session_id=session_id):
            if self._user_waiting is not None and self._user_waiting(principal, session_id):
                return False
            tail = self._journal.last_turn(principal=principal, session_id=session_id)
            if tail is not None:
                if self._finish_interrupted_goal(tail):
                    return True
                if (tail.source_platform != "web" or tail.final_message is None
                        or tail.final_message.disposition not in {"answer", "limitation"}
                        or bool({"paused", "plan_review"} & tail.execution_restrictions)
                        or self._journal.active_work(parent_task(tail))
                        or self._durable_tools.has_unsettled_commands(tail)
                        or any(op.receipt is None or op.receipt.status == "unknown" for op in tail.workspace_changes)):
                    return False
                self._validate_turn_input(tail, session_id, list(tail.messages), principal, "web", tail.input_artifact_refs)
            source = self._session_goals.next_round(principal, session_id)
            if source is None:
                return False
            instruction = self._prompts.render("conversation.goal.round", goal=source.model_dump_json())
            self._respond(session_id=session_id, principal=principal, source_platform="web",
                message=ConversationMessage(role="system", content=instruction), goal_round=source,
                input_artifact_refs=tail.input_artifact_refs if tail is not None else (),
                create_session=tail is None)
            return True

    def _finish_interrupted_goal(self, tail: InteractionTrace) -> bool:
        if (tail.goal_round is None or tail.source_platform != "web" or tail.final_message is not None
                or self._goal_gate(tail) == "active" or self._journal.active_work(parent_task(tail))
                or self._recorded_turn_view(tail, self._turn_working_plan(tail)) is not None):
            return False
        self.respond(session_id=tail.session_id, principal=tail.principal, source_platform="web", turn_id=tail.turn_id)
        return True

    def _respond(
        self, *, session_id: SessionId, principal: AuthenticatedPrincipal, source_platform: str,
        message: ConversationMessage | None = None, turn_id: str | None = None,
        client_request_id: str | None = None, create_session: bool | None = False,
        input_artifact_refs: tuple[ResourceRef, ...] = (), on_registered: Callable[[str], None] | None = None,
        on_turn_stopping: Callable[[], None] | None = None, goal_round: GoalRoundSource | None = None,
    ) -> ConversationTurnView:
        if not session_id:
            raise ConversationInputError("session_id must not be empty")
        if goal_round is not None:
            identity = json.dumps([principal.principal_id, session_id, goal_round.goal_id, goal_round.round_number])
            run_ref = f"turn_goal_{sha256(identity.encode()).hexdigest()[:24]}"
        elif message is not None:
            if message.role != "user" or not client_request_id or turn_id is not None:
                raise ConversationInputError("提交新轮次需要一条用户消息和请求标识")
            if create_session is None and source_platform != "feishu":
                raise ConversationInputError("此入口需明确创建或续接会话")
            run_ref = submitted_turn_id(principal, session_id, client_request_id)
            prior = self._journal.get(run_ref)
            if prior is not None:
                return self._submitted_turn_view(
                    prior, session_id, message, principal, source_platform, input_artifact_refs,
                    create_session, on_registered,
                )
        elif turn_id is not None:
            run_ref = turn_id
        else:
            raise ConversationInputError("恢复需要原轮次标识")
        try:
            with (self._journal.exclusive_session(principal=principal, session_id=session_id),
                  self._journal.exclusive_run(run_ref)):
                prior = self._journal.get(run_ref)
                if message is None:
                    if prior is None:
                        raise ConversationOperationNotFound("interaction turn not found")
                    messages, input_artifact_refs = list(prior.messages), prior.input_artifact_refs
                elif prior is not None:
                    return self._submitted_turn_view(
                        prior, session_id, message, principal, source_platform, input_artifact_refs,
                        create_session, on_registered,
                    )
                else:
                    messages = self._next_turn_messages(session_id, principal, message, create_session, source_platform)
                notify_step_end = None
                if self._session_event_listeners:
                    scope = ExecutionScope(principal=principal, turn_id=run_ref, session_id=session_id)
                    notify_step_end = self._step_end_publisher(scope, prior)
                try:
                    turn = self._respond_locked(
                        session_id=session_id,
                        messages=messages,
                        principal=principal,
                        source_platform=source_platform,
                        turn_id=run_ref,
                        input_artifact_refs=input_artifact_refs,
                        on_registered=on_registered,
                        on_turn_stopping=on_turn_stopping,
                        notify_step_end=notify_step_end,
                        goal_round=prior.goal_round if prior is not None else goal_round,
                        requested_session_creation=create_session if message is not None and message.role == "user" else None,
                    )
                except ConversationFailure as error:
                    trace = self._journal.get(run_ref)
                    research_bound = trace is not None and trace.bash_profile_digest is not None
                    if error.failure_stage in {"model_capacity", "application_budget"} or research_bound:
                        if trace is not None and trace.principal == principal:
                            usage = trace.usage
                            for response in error.prior_responses:
                                usage = self._record_model_usage(usage, response)
                            if error.response is not None:
                                usage = self._record_model_usage(
                                    usage,
                                    error.response,
                                    model_turn=error.operation == "agent_interaction_turn", run_ref=run_ref,
                                )
                            if (research_bound and error.failure_stage == "provider_request"
                                    and not error.provider_response_complete):
                                usage = usage.model_copy(update={
                                    "provider_usage_complete": False, "model_calls": None,
                                    "input_tokens": None, "output_tokens": None,
                                })
                            if usage != trace.usage:
                                self._journal.update(
                                    ExecutionScope(
                                        principal=principal,
                                        turn_id=run_ref,
                                        session_id=session_id,
                                    ),
                                    lambda latest: latest.model_copy(
                                        update={
                                            "revision": latest.revision + 1,
                                            "usage": usage,
                                        }
                                    ),
                                )
                            if error.failure_stage == "application_budget":
                                return self._fail_closed_limitation(
                                    session_id, run_ref, principal, messages, list(trace.inputs), usage,
                                    list(trace.execution_order), list(trace.concurrent_batches), list(trace.context_composition),
                                    working_plan=trace.working_plan,
                                    message=str(error),
                                )
                    raise
                finally:
                    if notify_step_end is not None:
                        notify_step_end(None)
                return turn
        except ConversationWriterBusy as exc:
            if message is None:
                raise
            prior = self._journal.get(run_ref)
            if prior is None:
                tail = self._journal.last_turn(principal=principal, session_id=session_id)
                if tail is not None:
                    raise ConversationTurnBlocked(tail.turn_id) from exc
                raise
            return self._submitted_turn_view(
                prior, session_id, message, principal, source_platform, input_artifact_refs,
                create_session, on_registered,
            )

    def steer_turn(self, run_ref: str, *, principal: AuthenticatedPrincipal,
                   request: TurnSteeringRequest) -> InteractionTrace:
        trace = self.trace(run_ref, principal=principal)
        if trace is None:
            raise ConversationOperationNotFound("interaction turn not found")
        try:
            with self._journal.exclusive_run(run_ref):
                active = False
        except ConversationWriterBusy:
            active = True
        self._journal.submit_steering(ExecutionScope(
            principal=principal, turn_id=run_ref, session_id=trace.session_id,
        ), request, active=active)
        return trace

    def _next_turn_messages(
        self, session_id: SessionId, principal: AuthenticatedPrincipal,
        message: ConversationMessage, create_session: bool | None, source_platform: str,
    ) -> list[ConversationMessage]:
        tail = self._journal.last_turn(principal=principal, session_id=session_id)
        if tail is None:
            if create_session is False and (
                source_platform != "web" or self._session_goals is None
                or self._session_goals.get(principal, session_id).goal is None
            ):
                raise ConversationOperationNotFound("会话不存在")
            return [message]
        if create_session:
            raise ConversationOperationConflict("会话已存在")
        if (message.role == "user" and source_platform == "web" and self._session_goals is not None
                and self._finish_interrupted_goal(tail)):
            tail = self._journal.get(tail.turn_id)
        view = self._recorded_turn_view(tail, self._turn_working_plan(tail))
        unresolved_workspace = any(
            item.receipt is None or item.receipt.status == "unknown" for item in tail.workspace_changes
        )
        if (view is None or view.disposition in {"confirmation_required", "waiting_results"}
                or view.pending_confirmation is not None
                or unresolved_workspace or self._durable_tools.has_unsettled_commands(tail)):
            raise ConversationTurnBlocked(tail.turn_id)
        return [*tail.messages, view.message, message]

    def _submitted_turn_view(
        self,
        prior: InteractionTrace,
        session_id: SessionId,
        message: ConversationMessage,
        principal: AuthenticatedPrincipal,
        source_platform: str,
        input_artifact_refs: tuple[ResourceRef, ...],
        create_session: bool | None,
        on_registered: Callable[[str], None] | None,
    ) -> ConversationTurnView:
        self._validate_turn_input(
            prior, session_id, list(prior.messages), principal, source_platform, input_artifact_refs,
        )
        if prior.messages[-1] != message or create_session != prior.requested_session_creation:
            raise ConversationOperationConflict("请求标识已绑定不同的用户输入")
        if on_registered is not None:
            on_registered(prior.turn_id)
        if prior.final_message is not None:
            prior = self._recover_model_costs(prior)
        view = self._recorded_turn_view(prior, self._turn_working_plan(prior))
        if view is None:
            raise ConversationTurnPending()
        return view

    def _validate_turn_input(
        self,
        prior: InteractionTrace,
        session_id: SessionId,
        messages: list[ConversationMessage],
        principal: AuthenticatedPrincipal,
        source_platform: str,
        input_artifact_refs: tuple[ResourceRef, ...],
    ) -> None:
        self._require_trace_scope(prior, principal, action="conversation_run_resume")
        if prior.session_id != session_id:
            raise ConversationOperationConflict("turn_id is bound to a different session")
        if prior.source_platform != source_platform:
            raise ConversationOperationConflict("恢复须使用原轮次的入口")
        if prior.messages != tuple(messages) or prior.input_artifact_refs != input_artifact_refs:
            raise ConversationOperationConflict("turn_id is bound to different turn input")
        if prior.deployment_digest is not None and (
            self._experiment_deployment is None or self._experiment_deployment.deployment_digest != prior.deployment_digest):
            raise PermissionError("original experiment deployment is no longer available")
        if prior.bash_authorization_digest is not None:
            require_bash_authorization(prior, self._bash_authorization)
        if (prior.answer_protocol_version != AnswerProtocolVersion.MARKDOWN_STATUS
                or prior.answer_result_binding != self._answer_result.config):
            raise ConversationOperationConflict("原运行的回答模块绑定缺失或与本次装配不同，请使用新对话进行独立运行。")
        if prior.tool_profile_binding != self._tool_profile:
            raise ConversationOperationConflict("原轮次的 Conversation 工具组与当前配置不同，请使用原配置恢复。")
        self._require_skill_scope(prior, self._skill_scope_digest(principal, session_id, source_platform))
        if prior.workspace_changes and source_platform != "web":
            raise PermissionError("工作区对话只能通过 Web 恢复")

    def _skill_scope_digest(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, source_platform: str,
    ) -> str | None:
        return (self._skill_tools.scope_digest(principal, session_id, source_platform=source_platform)
                if self._skill_tools is not None else None)

    def _require_skill_scope(self, trace: InteractionTrace, current_digest: str | None) -> None:
        if trace.skill_scope_digest != current_digest:
            raise ConversationOperationConflict(self._prompts.render("skills.scope_changed"))

    def _turn_working_plan(self, prior: InteractionTrace) -> ConversationWorkingPlan | None:
        if prior.working_plan is not None:
            return prior.working_plan
        predecessors = prior_analysis_turns(prior, task_traces(prior, self._journal))
        working_plan = next((source.working_plan for source in reversed(predecessors)
                             if source.working_plan is not None), None)
        if working_plan is not None and plan_result_delivered(working_plan, predecessors):
            return None
        return working_plan

    def _recorded_turn_view(
        self, prior: InteractionTrace, working_plan: ConversationWorkingPlan | None,
        *, validate_delivery: bool = True,
    ) -> ConversationTurnView | None:
        session_id, run_ref = prior.session_id, prior.turn_id
        pending_workspace = next((item for item in prior.workspace_changes if item.receipt is None), None)
        if pending_workspace is not None:
            if self._workspace_changes is None:
                raise ConversationOperationConflict("当前部署未装配工作区授权")
            return self._workspace_confirmation(pending_workspace, working_plan)
        if prior.workspace_changes:
            receipt = prior.workspace_changes[-1].receipt
            if receipt is not None and receipt.status != "applied":
                message = {
                    "rejected": "你已拒绝这份工作区变更清单，未执行其中的操作。",
                    "unknown": "工作区变更有操作结果未知，已停止后续派发。请先核对实际文件状态。",
                    "blocked": "工作区变更被当前策略阻止，后续操作未执行。请查看已记录的执行结果。",
                }[receipt.status]
                return ConversationTurnView(
                    session_id=session_id, turn_id=run_ref, disposition="limitation",
                    message=ConversationMessage(role="assistant", content=message), working_plan=working_plan,
                )
        if prior.final_message is not None:
            resources = self._deferred_delivery_resources(prior)
            if validate_delivery and prior.deployment_digest is not None and prior.final_message.disposition == "answer":
                if self._experiment_completion is None:
                    raise ConversationFailure(self._prompts.render('conversation.service.experiment_restore_validation_unavailable'))
                self._experiment_completion.validate(prior)
            return ConversationTurnView(
                resources=resources,
                turn_id=run_ref,
                session_id=session_id,
                disposition=prior.final_message.disposition,
                message=ConversationMessage(
                    role="assistant", content=prior.final_message.message
                ),
                working_plan=working_plan,
            )
        if (waiting := prior.pending_plan_review) is not None:
            return self._plan_review_view(
                run_ref, session_id, waiting.working_plan_snapshot, waiting.plan_review_message or "",
            )
        if self._deferred is not None:
            parent = parent_task(prior)
            if self._journal.deferred_closed(parent):
                return ConversationTurnView(turn_id=run_ref, session_id=session_id, disposition="limitation",
                    message=ConversationMessage(role="assistant", content="原任务的后台处理已关闭。"),
                    resources=self._deferred_delivery_resources(prior), working_plan=working_plan)
            if (wait := self._journal.waiting_for(parent)) is not None:
                return ConversationTurnView(turn_id=run_ref, session_id=session_id, disposition="waiting_results",
                    message=ConversationMessage(role="assistant", content=wait.progress or "已受理，正在等待结果。"),
                    working_plan=working_plan)
        return None

    def _deferred_delivery_resources(self, trace: InteractionTrace) -> tuple[ArtifactResourceItem, ...]:
        if self._artifact_port is None or self._deferred is None:
            return ()
        notices = self._journal.reportable_deliveries(parent_task(trace))
        outputs: dict[str, ResourceRef] = {}
        for notice in sorted(notices, key=lambda item: item.source_order):
            for output in notice.outputs:
                outputs[output.slot] = output.ref
        refs = dict.fromkeys(ref for ref in (
            *(ref for notice in notices for ref in notice.resource_refs), *outputs.values(),
        ) if ref.resource_type == "artifact" and ref.owner == trace.principal)
        resources = []
        for ref in refs:
            try:
                resources.append(self._artifact_port.resource_item(ref, principal=trace.principal, owner=trace.principal))
            except (FileNotFoundError, PermissionError, KeyError):
                continue
        return tuple(resources)

    def add_session_event_listener(self, listener: ConversationEventListener) -> None:
        """Register a listener while assembling this service for a run."""
        self._session_event_listeners = (*self._session_event_listeners, listener)

    def add_loop_feedback_provider(self, provider: LoopFeedbackProvider) -> None:
        self._loop_feedback_providers = (*self._loop_feedback_providers, provider)

    def _publish_session_event(self, event: ConversationEvent) -> None:
        for listener in self._session_event_listeners:
            try:
                listener(event)
            except Exception as error:
                location = f"轮次 {event.scope.turn_id}"
                if isinstance(event, StepEndEvent):
                    location += f"，Step {event.step}"
                _LOGGER.warning("%s 监听失败，%s (%s)", event.type, location, type(error).__name__)

    def _claim_steering(
        self,
        scope: ExecutionScope,
        prior: InteractionTrace | None = None,
    ) -> InteractionTrace:
        if not self._session_event_listeners:
            return self._journal.claim_steering(scope)
        before = prior if prior is not None else self._journal.get(scope.turn_id)
        committed = self._journal.claim_steering(scope)
        if before is not None:
            for message in committed.steering[len(before.steering):]:
                self._publish_session_event(UserMessageEvent(scope=scope, content=message.text, source="steering"))
        return committed

    def _step_end_publisher(
        self,
        scope: ExecutionScope,
        initial_trace: InteractionTrace | None,
    ) -> Callable[[InteractionTrace | None], None]:
        """Publish each closed Step once per drive, including steering re-entry."""
        initial_decisions = initial_trace.model_decisions if initial_trace is not None else ()
        notified_through = max(
            (record.step_no for record in initial_decisions if record.step_no is not None and record.consumed),
            default=0,
        )

        def notify(trace: InteractionTrace | None) -> None:
            nonlocal notified_through
            if trace is None:
                try:
                    trace = self._journal.get(scope.turn_id)
                except Exception as error:
                    _LOGGER.warning("读取 step/end 的 Journal 记录失败 (%s)", type(error).__name__)
                    return
            if (
                trace is None or trace.turn_id != scope.turn_id
                or trace.principal != scope.principal or trace.session_id != scope.session_id
            ):
                return
            for record in trace.model_decisions:
                step_no = record.step_no
                if step_no is None or step_no <= notified_through or not record.consumed:
                    continue
                notified_through = step_no
                self._publish_session_event(StepEndEvent(scope=scope, step=step_no))

        return notify

    def _respond_locked(self, **arguments) -> ConversationTurnView:
        while True:
            try:
                return self._run_locked(**arguments)
            except ConversationSteeringPending:
                # The candidate was journaled without publishing its answer.
                continue

    def _run_locked(
        self,
        *,
        session_id: SessionId,
        messages: list[ConversationMessage],
        principal: AuthenticatedPrincipal,
        source_platform: str = "web",
        turn_id: str,
        input_artifact_refs: tuple[ResourceRef, ...] = (),
        on_registered: Callable[[str], None] | None = None,
        on_turn_stopping: Callable[[], None] | None = None,
        notify_step_end: Callable[[InteractionTrace | None], None] | None = None,
        goal_round: GoalRoundSource | None = None,
        requested_session_creation: bool | None = None,
    ) -> ConversationTurnView:
        if not messages or messages[-1].role != ("system" if goal_round is not None else "user"):
            raise ConversationInputError("轮次输入与来源不符")
        if self._model_client is None:
            raise ConversationFailure(
                "conversation model is not configured",
                reason_code="model_not_configured",
                failure_stage="application_configuration",
            )
        owner = principal
        run_ref = turn_id
        prior = self._journal.get(run_ref)
        if prior is None:
            tail = self._journal.last_turn(principal=principal, session_id=session_id)
            skill_scope_digest = self._skill_scope_digest(principal, session_id, source_platform)
            if tail is not None:
                self._require_skill_scope(tail, skill_scope_digest)
            if tail is not None and (
                tail.answer_protocol_version != AnswerProtocolVersion.MARKDOWN_STATUS
                or tail.answer_result_binding != self._answer_result.config
            ):
                raise ConversationOperationConflict("同一对话不能更换答复测试模式，请使用独立对话。")
            if len(set(input_artifact_refs)) != len(input_artifact_refs):
                raise ConversationInputError("input_artifact_refs contains duplicate references")
            sources = []
            for ref in input_artifact_refs:
                if ref.resource_type != "artifact" or ref.owner != principal or self._artifact_port is None:
                    raise PermissionError("initial Artifact reference is not authorized")
                sources.append(ArtifactSourceInput(resource=self._artifact_port.resource_item(
                    ref, principal=principal, owner=principal)))
            deployment = self._experiment_deployment
            bound = deployment is not None and deployment.authorized_principal == principal and all(
                item.resource_ref in input_artifact_refs for item in deployment.materials if item.role != "test_qrels")
            authorization = self._bash_authorization
            analysis_bound = (authorization is not None and authorization.authorized_principal == principal
                              and authorization.conversation_id == session_id)
            if goal_round is not None and tail is not None:
                analysis_bound = analysis_bound and tail.bash_authorization_digest is not None
                bound = bound and tail.deployment_digest is not None
            if analysis_bound and any(
                item.bash_authorization_digest is not None
                and item.bash_authorization_digest != authorization.authorization_digest
                for item in self._journal.session_runs(principal=principal, session_id=session_id)
            ):
                raise PermissionError("同一分析对话不能更换授权身份并重置额度")
            now = datetime.now(UTC)
            inherited_read_only = False
            direct_goal_command = None
            if goal_round is not None:
                origin_id = self._session_goals.creation_turn(principal, session_id, goal_round.goal_id)
                origin = self._journal.get(origin_id) if origin_id is not None else None
                inherited_read_only = any(
                    source is not None and "read_only" in source.execution_restrictions for source in (origin, tail)
                )
                if tail is None and goal_round.round_number == 1:
                    direct_goal_command = self._session_goals.creation_command(principal, session_id, goal_round.goal_id)
                    if direct_goal_command is None:
                        raise ConversationOperationConflict("空会话的首个 Goal 轮次缺少用户创建命令")
            prior = InteractionTrace(
                timing=TurnTiming.start(),
                goal_round=goal_round,
                direct_goal_command=direct_goal_command,
                requested_session_creation=requested_session_creation,
                inherited_read_only=inherited_read_only,
                answer_protocol_version=AnswerProtocolVersion.MARKDOWN_STATUS,
                answer_result_binding=self._answer_result.config,
                tool_profile_binding=self._tool_profile,
                skill_scope_digest=skill_scope_digest,
                turn_id=run_ref, session_id=session_id, principal=principal,
                source_platform=source_platform,
                deferred_deadline_at=(now + timedelta(seconds=self._deferred.config.deadline_seconds)
                                      if self._deferred is not None else None),
                messages=tuple(messages), input_artifact_refs=tuple(input_artifact_refs), inputs=tuple(sources),
                usage=CommittedUsage(provider_usage_complete=True, model_calls=0, input_tokens=0, output_tokens=0),
                deployment_digest=deployment.deployment_digest if bound else None,
                bash_authorization_digest=authorization.authorization_digest if analysis_bound else None,
                run_deadline_at=(now + timedelta(seconds=authorization.turn_timeout_seconds)
                                 if analysis_bound else now + timedelta(seconds=deployment.limits.run_timeout_seconds)
                                 if bound else None),
                max_execution_seconds=(authorization.max_execution_seconds if analysis_bound
                                       else deployment.limits.max_execution_seconds if bound else None),
            )
            self._journal.put(prior)
            if self._session_event_listeners:
                scope = ExecutionScope(principal=principal, session_id=session_id, turn_id=run_ref)
                self._publish_session_event(TurnStartEvent(scope=scope))
                if goal_round is None:
                    self._publish_session_event(UserMessageEvent(
                        scope=scope, content=prior.messages[-1].content, source="user",
                    ))
            if on_registered is not None:
                on_registered(run_ref)
        self._validate_turn_input(prior, session_id, messages, principal, source_platform, input_artifact_refs)
        prior = self._recover_model_costs(prior)
        if self._deferred is not None and prior.final_message is None:
            self._journal.resume_deferred(ExecutionScope(principal=principal, session_id=session_id, turn_id=run_ref),
                parent_task(prior), steering=bool(self._journal.pending_steering(run_ref)))
            prior = self._journal.get(run_ref)
        working_plan = self._turn_working_plan(prior)
        existing_view = self._recorded_turn_view(prior, working_plan)
        if existing_view is not None:
            return existing_view
        inputs: list[InteractionInput] = list(prior.inputs)
        execution_order = list(prior.execution_order)
        concurrent_batches = list(prior.concurrent_batches)
        context_composition = list(prior.context_composition)
        usage = prior.usage
        inputs, usage, execution_order = self._recover_accepted_requests(
            run_ref=run_ref, principal=principal, owner=owner, session_id=session_id,
            source_platform=source_platform, inputs=inputs, usage=usage, execution_order=execution_order,
        )
        while True:
            trace = self._journal.get(run_ref)
            if notify_step_end is not None:
                notify_step_end(trace)
            plan_review_required = "plan_review" in trace.execution_restrictions
            usage = trace.usage
            goal_gate = self._goal_gate(trace)
            if goal_gate != "active" and self._durable_tools.has_unsettled_commands(trace):
                raise ConversationTurnBlocked(trace.turn_id)
            if goal_gate == "superseded":
                message = self._prompts.get("conversation.goal.round_superseded").template
                pending = next((record for record in reversed(trace.responded_steps) if not record.consumed), None)
                if pending is not None and pending.assistant is not None and pending.assistant.call_ids:
                    inputs.append(DecisionFeedback(action_id="goal_round", reason_code="goal_round_superseded",
                                                   message=message, disposition="fail_closed"))
                return self._fail_closed_limitation(session_id, run_ref, principal, messages,
                    inputs, usage, execution_order, concurrent_batches, context_composition,
                    working_plan=working_plan, message=message)
            scope = ExecutionScope(principal=principal, turn_id=run_ref, session_id=session_id)
            trace = self._model_journal_call("agent_interaction_turn", self._model_invocations.recover_model_response_originals, scope)
            if not any(record.step_no is not None and not record.consumed for record in trace.model_decisions):
                trace = self._claim_steering(scope, trace)
            usage = trace.usage
            decision = self._pending_final_candidate(inputs, trace)
            model_response = None
            protocol_feedback = None
            rejected_intervals: list[ToolCallInterval] = []
            decision_trace = self._journal.get(run_ref)
            paid_main = any(not record.consumed and record.active_response_refs
                and record.operation == "agent_interaction_turn" for record in decision_trace.model_decisions)
            if decision is None and not paid_main:
                if deadline_elapsed(trace.run_deadline_at):
                    return self._fail_closed_limitation(
                        session_id, run_ref, principal, messages, inputs, usage, execution_order,
                        concurrent_batches, context_composition,
                        working_plan=working_plan, message=self._prompts.render('conversation.service.run_deadline_limitation'),
                    )
                if self._budget.new_decision_exhausted(decision_trace, usage):
                    return self._budget_exhausted(
                        session_id,
                        run_ref,
                        principal,
                        messages,
                        inputs,
                        usage,
                        execution_order,
                        concurrent_batches,
                        context_composition,
                                    working_plan,
                    )
            capabilities = self._effective_capabilities(run_ref=run_ref, source_platform=source_platform)
            if decision is None:
                decision, model_response, composition, protocol_feedback = self._decide(
                    rejected_intervals=rejected_intervals,
                    run_ref=run_ref, messages=messages, source_platform=source_platform,
                    capabilities=capabilities,
                    inputs=inputs, usage=usage, turn_index=usage.model_turns, working_plan=working_plan)
                if self._deferred is not None:
                    recorded_inputs = self._journal.get(run_ref).inputs
                    inputs = list(recorded_inputs)
                usage = self._record_model_usage(self._journal.get(run_ref).usage, model_response, model_turn=True, run_ref=run_ref)
                if not any(item.turn_index == composition.turn_index for item in context_composition):
                    context_composition.append(composition)
                self._commit(run_ref, principal, messages, inputs, usage, execution_order,
                    concurrent_batches, context_composition,
                    working_plan=working_plan, model_response=model_response, consume_step=False)
            if protocol_feedback is not None:
                inputs.append(protocol_feedback)
                self._commit(
                    run_ref,
                    principal,
                    messages,
                    inputs,
                    usage,
                    execution_order,
                    concurrent_batches,
                    context_composition,
                    working_plan=working_plan,
                    tool_intervals=tuple(rejected_intervals),
                )
                continue
            assert decision is not None
            trace = self._journal.get(run_ref)
            if self._goal_gate(trace) == "superseded":
                continue
            step_no = trace.current_step_no
            if isinstance(decision, FinalMessage):
                if self._deferred is not None and decision.disposition == "answer":
                    parent = parent_task(trace)
                    if self._journal.pending_deliveries(parent) or self._journal.active_work(parent):
                        inputs.append(DecisionFeedback(action_id="deferred_results", reason_code="deferred_results_pending",
                            message="后台结果尚未完成交付。请读取已有结果，或用 await_results 等待已受理的工作并告知阶段进展。"))
                        self._commit(run_ref, principal, messages, inputs, usage, execution_order,
                                     concurrent_batches, context_composition, working_plan=working_plan)
                        continue
                if plan_review_required:
                    inputs.append(required_plan_review_feedback())
                    self._commit(
                        run_ref,
                        principal,
                        messages,
                        inputs,
                        usage,
                        execution_order,
                        concurrent_batches,
                        context_composition,
                        working_plan=working_plan,
                    )
                    continue
                if self._pending_final_candidate(inputs, trace) != decision:
                    inputs.append(self._answer_submission(decision, run_ref=run_ref, principal=principal, turn=step_no))
                    self._commit(run_ref, principal, messages, inputs, usage, execution_order,
                                 concurrent_batches, context_composition, working_plan=working_plan)
                if prior.deployment_digest is not None and decision.disposition == "answer":
                    if self._experiment_completion is None:
                        raise ConversationFailure(self._prompts.render('conversation.service.experiment_delivery_check_unavailable'))
                    try:
                        self._experiment_completion.validate(self._journal.get(run_ref))
                    except DeliveryIncomplete as error:
                        inputs.append(self._experiment_completion_feedback(error))
                        self._commit(run_ref, principal, messages, inputs, usage, execution_order,
                                     concurrent_batches, context_composition, working_plan=working_plan)
                        continue
                if (
                    decision.disposition == "answer"
                    and on_turn_stopping is not None
                    and not self._journal.pending_steering(run_ref)
                ):
                    on_turn_stopping()
                if decision.disposition == "answer" and working_plan is not None:
                    working_plan = complete_working_plan(
                        working_plan,
                        inputs=tuple(inputs),
                    )
                try:
                    self._commit(run_ref, principal, messages, inputs, usage, execution_order,
                                 concurrent_batches, context_composition, final_message=decision,
                                 working_plan=working_plan)
                except ConversationDeferredPending:
                    self._commit(run_ref, principal, messages, inputs, usage, execution_order,
                                 concurrent_batches, context_composition, working_plan=working_plan)
                    continue
                return ConversationTurnView(
                    turn_id=run_ref,
                    session_id=session_id,
                    disposition=decision.disposition,
                    resources=self._deferred_delivery_resources(self._journal.get(run_ref)),
                    message=ConversationMessage(
                        role="assistant", content=decision.message
                    ),
                    working_plan=working_plan,
                )

            assert isinstance(decision, DecodedToolBatch)
            if model_response is None or not model_response.response_records:
                raise ConversationOperationConflict("动作派发缺少已封存的主模型响应")
            origin = ModelToolOrigin(invocation_id=model_response.response_records[-1].invocation_id)
            control = decision.control
            ordered_review = control is not None and control.review_in_order
            record = next(item for item in trace.responded_steps if item.invocation_id == origin.invocation_id)
            settled_ids = {item.call_id for item in record.dispositions}
            settled_ids.update(item.action_id for item in inputs[record.input_start:]
                               if isinstance(item, (ActionObservation, DecisionFeedback)))
            interrupted = {interval.call_id: interval for interval in record.tool_intervals
                           if interval.settled_at is None and interval.call_id not in settled_ids}
            pending_rejections = {
                item.action_id: item for item in decision.calls
                if isinstance(item, DecisionFeedback) and item.action_id not in settled_ids
            }
            if pending_rejections:
                inputs.extend(pending_rejections.values())
                self._commit(run_ref, principal, messages, inputs, usage, execution_order, concurrent_batches,
                             context_composition, working_plan=working_plan, consume_step=False,
                             tool_intervals=ToolCallInterval.settle_batch(
                                 pending_rejections, datetime.now(UTC)))
            committed_call_ids = self._committed_call_ids(trace)
            duplicate_await = sum(action.tool_name == AWAIT_RESULTS for action in decision.actions) > 1

            def settle_segment(actions: tuple[ToolCallProposal, ...], *, complete: bool,
                               preceding: tuple[ToolCallProposal, ...] = ()) -> ConversationTurnView | None:
                nonlocal usage
                latest = self._journal.get(run_ref)
                intervals = []
                runnable = []
                for action in actions:
                    if action.action_id in settled_ids:
                        continue
                    if (marker := interrupted.get(action.action_id)) is not None:
                        inputs.append(ActionObservation(
                            kind="tool_result", action_id=action.action_id, capability_id=action.tool_name,
                            status="unknown", evidence_eligible=False,
                            payload={"ok": False, "error_kind": "unknown",
                                     "error": self._prompts.get("conversation.dispatch.unsettled").template,
                                     "dispatch_settled": False},
                        ))
                        execution_order.append(action.action_id)
                        intervals.append(marker.model_copy(update={"settled_at": datetime.now(UTC)}))
                        usage = usage.model_copy(update={"tool_calls": usage.tool_calls + 1})
                    else:
                        runnable.append(action)
                if (interrupted or any(isinstance(item, ActionObservation)
                        and item.payload.get("dispatch_settled") is False
                        for item in inputs[record.input_start:])):
                    rejected_at = datetime.now(UTC)
                    for action in runnable:
                        inputs.append(DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                            reason_code="prior_dispatch_unsettled",
                            message=self._prompts.get("conversation.dispatch.unsettled").template))
                    intervals.extend(ToolCallInterval.settle_batch((x.action_id for x in runnable), rejected_at))
                    runnable.clear()

                if runnable and latest.bash_authorization_digest is not None:
                    self._admit_research_model_call(run_ref, usage)
                    latest = self._journal.get(run_ref)
                if runnable and self._budget.action_dispatch_exhausted(latest):
                    budget_message = self._prompts.get("conversation.service.execution_budget_limitation").template
                    if not ordered_review:
                        return self._budget_exhausted(
                            session_id, run_ref, principal, messages, inputs, usage, execution_order,
                            concurrent_batches, context_composition, working_plan,
                            actions=tuple(runnable), rejected_intervals=tuple(intervals),
                        )
                    for action in runnable:
                        inputs.append(DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                            reason_code="budget_exhausted", message=budget_message, disposition="fail_closed"))
                    intervals.extend(ToolCallInterval.settle_batch((x.action_id for x in runnable), datetime.now(UTC)))
                    runnable.clear()

                confirmations = () if self._budget.tool_calls_exhausted(usage) else tuple(
                    (action, handler.prepare_confirmation) for action in runnable
                    if (handler := self._tool_handlers.resolve(action.handler_key)) is not None
                    and handler.prepare_confirmation is not None
                )
                for action, prepare_confirmation in confirmations:
                    started = datetime.now(UTC)
                    feedback = self._dispatch_boundary(latest, action)
                    if feedback is None:
                        try:
                            operation = prepare_confirmation(
                                self._tool_step_call(action, latest, source_platform, origin), latest,
                                len(decision.calls), action.action_id in committed_call_ids,
                                active_working_plan_step_id(working_plan),
                            )
                        except (ValueError, PermissionError, ConversationOperationConflict) as error:
                            feedback = self._name_action_feedback(self._application_operation_feedback(action, error), runnable)
                        else:
                            return self._workspace_confirmation(operation, working_plan)
                    inputs.append(feedback)
                    denied = (action,) if ordered_review else tuple(runnable)
                    intervals.extend(ToolCallInterval.settle_batch((item.action_id for item in denied), started))
                    runnable = [item for item in runnable if item not in denied]
                    if not ordered_review:
                        break

                observed_ids = {item.action_id for item in inputs[record.input_start:]
                                if isinstance(item, ActionObservation)}
                results, usage, parallel_batches = self._execute_actions(
                    tuple(runnable), session_id=session_id, run_ref=run_ref, principal=principal,
                    owner=owner, source_platform=source_platform, origin=origin, usage=usage,
                    committed_action_ids=committed_call_ids,
                    committed_inputs=self._task_inputs(self._task_turns(run_ref), inputs),
                    plan_step_id=active_working_plan_step_id(working_plan), track_dispatch=ordered_review,
                    duplicate_await=duplicate_await,
                    earlier_requests=tuple(action for action in preceding if action.action_id in observed_ids),
                )
                inputs.extend(item.interaction_input for item in results)
                execution_order.extend(item.action_id for item in results if isinstance(item.interaction_input, ActionObservation))
                concurrent_batches.extend(parallel_batches)
                wait = (self._deferred.wait_from(inputs[record.input_start:])
                        if self._deferred is not None and complete else None)
                self._commit(
                    run_ref, principal, messages, inputs, usage, execution_order, concurrent_batches,
                    context_composition, working_plan=working_plan, deferred_wait=wait, consume_step=complete,
                    tool_intervals=(*intervals, *(item.interval for item in results if item.interval is not None)),
                )
                if complete:
                    return self._recorded_turn_view(self._journal.get(run_ref), working_plan)
                return None

            remaining = decision.actions
            preceding = ()
            if control is not None:
                if ordered_review:
                    control_index = decision.calls.index(control)
                    preceding = tuple(item for item in decision.calls[:control_index] if isinstance(item, ToolCallProposal))
                    remaining = remaining[len(preceding):]
                    if preceding:
                        result = settle_segment(preceding, complete=False)
                        if result is not None:
                            return result

                if control.call_id not in settled_ids:
                    latest = self._journal.get(run_ref)
                    effect = self._settle_control_tool(
                        control, latest, working_plan,
                        committed_call_ids=committed_call_ids, has_business_calls=bool(decision.actions),
                    )
                    if effect.feedback is not None:
                        inputs.append(effect.feedback)
                    if effect.disposition is not None and effect.disposition.working_plan_snapshot is not None:
                        working_plan = effect.disposition.working_plan_snapshot
                    if effect.final is not None or (effect.feedback is not None and not ordered_review):
                        self._commit(
                            run_ref, principal, messages, inputs, usage, execution_order, concurrent_batches,
                            context_composition, working_plan=working_plan, final_message=effect.final,
                            call_dispositions=(effect.disposition,) if effect.disposition is not None else (),
                            tool_intervals=ToolCallInterval.settle_batch(
                                (action.action_id for action in remaining), datetime.now(UTC)),
                        )
                        if effect.final is not None:
                            return self._recorded_turn_view(self._journal.get(run_ref), working_plan)
                        continue
                    self._commit(
                        run_ref, principal, messages, inputs, usage, execution_order, concurrent_batches,
                        context_composition, working_plan=working_plan, consume_step=False,
                        call_dispositions=(effect.disposition,) if effect.disposition is not None else (),
                    )
            if (view := settle_segment(remaining, complete=True, preceding=preceding)) is not None:
                return view
            inputs = list(self._journal.get(run_ref).inputs)

    def _settle_control_tool(
        self, call: ControlToolCall, trace: InteractionTrace, working_plan: ConversationWorkingPlan | None,
        *, committed_call_ids: frozenset[str], has_business_calls: bool,
    ) -> ControlToolResult:
        if call.call_id in committed_call_ids:
            return ControlToolResult(feedback=self._duplicate_call_feedback(call.call_id, action_name=call.name))
        handler = self._tool_handlers.resolve_control(call.handler_key)
        if handler is None:
            return ControlToolResult(feedback=DecisionFeedback(
                action_id=call.call_id, action_name=call.name, reason_code="capability_missing",
                message="原步骤声明的会话控制能力已不可用。", disposition="fail_closed",
            ))
        effect = handler.settle(call, ControlToolContext(
            trace=trace, working_plan=working_plan, has_business_calls=has_business_calls,
        ))
        if effect.feedback is not None:
            return replace(effect, feedback=effect.feedback.model_copy(update={"action_name": call.name}))
        return effect

    def _experiment_completion_feedback(self, error: DeliveryIncomplete) -> DecisionFeedback:
        return DecisionFeedback(
            action_id="experiment-delivery", reason_code="experiment_delivery_incomplete",
            message=json.dumps([gap.model_dump(mode="json") for gap in error.gaps], ensure_ascii=False),
            required_repair=self._prompts.render('conversation.service.experiment_completion_repair'),
        )

    def _append_artifact_sources(self, run_ref, inputs):
        if self._artifact_port is None:
            return
        trace = self._journal.get(run_ref)
        existing = set(input_resource_refs(inputs))
        refs = list(trace_resource_refs(trace))
        control_refs = set(recorded_history_artifact_refs((trace,)))
        # Only the experiment's named publication contract supplies child files.
        for record in trace.experiment_records:
            if record.receipt is None:
                continue
            for result_ref in record.receipt.result_refs:
                snapshot = self._artifact_port.read_snapshot(
                    result_ref, principal=trace.principal, owner=trace.principal
                )
                published = PublishedExperimentResult.model_validate_json(
                    snapshot.content
                )
                refs.extend(
                    (
                        published.raw_result_ref,
                        published.rankings_ref,
                        published.coverage_ref,
                        published.metrics_ref,
                        published.per_query_ref,
                          published.corpus.resource_ref,
                          published.queries.resource_ref,
                    )
                )
        for ref in dict.fromkeys(refs):
            if ref in control_refs:
                continue
            if ref not in existing:
                try:
                    resource = self._artifact_port.resource_item(ref, principal=trace.principal, owner=trace.principal)
                except FileNotFoundError:
                    action_id = f"artifact-unavailable:{ref.resource_id}:{ref.revision}"
                    if not any(isinstance(item, DecisionFeedback) and item.action_id == action_id for item in inputs):
                        inputs.append(DecisionFeedback(action_id=action_id, reason_code="artifact_unavailable",
                            message=self._prompts.render('conversation.service.artifact_unavailable', resource=ref.model_dump_json()),
                            required_repair=self._prompts.render('conversation.service.artifact_unavailable_repair')))
                    continue
                inputs.append(ArtifactSourceInput(resource=resource))
                existing.add(ref)

    def _recover_accepted_requests(
        self,
        *,
        run_ref,
        principal,
        owner,
        session_id,
        source_platform,
        inputs,
        usage,
        execution_order,
    ):
        trace = self._journal.get(run_ref)
        observed = {
            item.action_id for item in inputs if isinstance(item, ActionObservation)
        }
        for accepted in trace.accepted_tool_requests:
            policy = self._durable_tools.recovery_policy(accepted)
            was_observed = accepted.action_id in observed
            if was_observed and not policy.requires_reconciliation(trace, accepted.action_id):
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
                    (session_id, run_ref, principal, owner, source_platform),
                    origin=accepted.origin, recovering=True,
                )
                observation = result.interaction_input.model_copy(
                    update={"plan_step_id": accepted.plan_step_id}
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
                usage = usage.model_copy(update={"tool_calls": usage.tool_calls + 1})
            self._append_artifact_sources(run_ref, inputs)
            self._journal.update(
                accepted.execution_scope,
                lambda latest: latest.model_copy(
                    update={
                        "revision": latest.revision + 1,
                        "inputs": tuple(inputs),
                        "usage": usage,
                        "execution_order": tuple(execution_order),
                    }
                ),
            )
        self._append_artifact_sources(run_ref, inputs)
        return inputs, usage, execution_order

    def list_sessions(self, *, principal: AuthenticatedPrincipal) -> tuple[ConversationSessionSummary, ...]:
        return self._journal.list_sessions(principal=principal)

    def session_history(
        self, session_id: SessionId, *, principal: AuthenticatedPrincipal,
    ) -> tuple[ConversationHistoryTurn, ...]:
        traces = self._journal.session_runs(principal=principal, session_id=session_id)
        if not traces:
            raise ConversationOperationNotFound("会话不存在")
        history: list[ConversationHistoryTurn] = []
        for trace in traces:
            view = self._recorded_turn_view(trace, trace.working_plan, validate_delivery=False)
            messages = [trace.messages[-1]] if trace.goal_round is None else []
            messages.extend(ConversationMessage(role="user", content=item.text) for item in trace.steering)
            progress = tuple(ConversationMessage(role="assistant",
                content=item.payload["data"].get("progress") or "已受理，正在等待结果。")
                for item in trace.inputs if isinstance(item, ActionObservation)
                and item.capability_id == AWAIT_RESULTS and item.status == "succeeded"
                and isinstance(item.payload.get("data"), dict)
                and item.payload["data"].get("wait_status") == "registered")
            if view is not None and view.disposition != "waiting_results":
                messages.append(view.message)
            input_refs = set(trace.input_artifact_refs)
            history.append(ConversationHistoryTurn(
                turn_id=trace.turn_id,
                goal_round=trace.goal_round,
                messages=tuple(messages),
                progress_messages=progress,
                input_artifacts=tuple(
                    item.resource for item in trace.inputs
                    if isinstance(item, ArtifactSourceInput)
                    and item.resource.resource_ref in input_refs
                    and item.resource.resource_ref.owner == principal
                ),
                disposition=view.disposition if view is not None else "pending",
                resources=view.resources if view is not None else (),
            ))
        return tuple(history)

    def trace(
        self,
        turn_id: str,
        *,
        principal: AuthenticatedPrincipal,
        audit_denial: bool = True,
    ) -> InteractionTrace | None:
        trace = self._journal.get(turn_id)
        if trace is not None:
            self._require_trace_scope(
                trace,
                principal,
                action="conversation_trace_read",
                audit_denial=audit_denial,
            )
        return trace

    def _require_trace_scope(
        self,
        trace: InteractionTrace,
        principal: AuthenticatedPrincipal,
        *,
        action: str,
        audit_denial: bool = True,
    ) -> None:
        if trace.principal == principal:
            return
        if audit_denial:
            self._policy_decisions.record(
                PolicyDecisionEvent(
                    action=action,
                    effect="deny",
                    rule="conversation_run_scope_mismatch",
                    reason="authenticated principal does not own the interaction run",
                    permission_scope="conversation_run:read",
                    resource=trace.turn_id,
                    user_id=principal.principal_id,
                    session_id=trace.session_id,
                    turn_id=trace.turn_id,
                )
            )
        raise PermissionError("interaction run scope mismatch")

    def _plan_review_view(self, run_ref, session_id, working_plan, message="") -> ConversationTurnView:
        return ConversationTurnView(
            turn_id=run_ref,
            session_id=session_id,
            disposition="plan_ready",
            message=ConversationMessage(
                role="assistant", content=message.strip() or self._prompts.render("conversation.service.plan_review_ready"),
            ),
            working_plan=working_plan,
        )

    @staticmethod
    def _workspace_confirmation(operation: WorkspaceChangeOperation, working_plan) -> ConversationTurnView:
        command = operation.command
        return ConversationTurnView(
            session_id=command.scope.session_id,
            turn_id=command.scope.turn_id,
            disposition="confirmation_required",
            message=ConversationMessage(role="assistant", content="请审核清单中的工作区变更并确认是否执行。"),
            pending_confirmation=WorkspaceChangeConfirmation(
                command_digest=command.digest, changes=command.arguments.changes,
            ),
            working_plan=working_plan,
        )

    def decide_workspace_changes(
        self, *, session_id: SessionId, turn_id: str,
        principal: AuthenticatedPrincipal, command_digest: str, decision: WorkspaceDecision,
    ) -> WorkspaceChangeReceipt:
        if not session_id:
            raise ConversationInputError("session_id must not be empty")
        with (self._journal.exclusive_session(principal=principal, session_id=session_id),
              self._journal.exclusive_run(turn_id)):
            trace = self._journal.get(turn_id)
            if self._workspace_changes is None or trace is None or trace.session_id != session_id:
                raise ConversationOperationNotFound("工作区命令不存在")
            self._require_trace_scope(trace, principal, action="workspace_changes_decision")
            return self._workspace_changes.decide(trace, digest=command_digest, decision=decision)

    def _application_operation_feedback(self, action, error):
        return DecisionFeedback(
            action_id=action.action_id,
            reason_code="application_operation_rejected",
            message=str(error),
            immutable_fields=("action_id", "tool_name"),
            required_repair=self._prompts.get("conversation.service.operation_repair").template,
            disposition="fail_closed",
        )

    def _record_model_usage(self, usage, response, *, model_turn=False, run_ref=None):
        if response.response_records:
            if not model_turn:
                return usage
            if run_ref is None:
                raise ConversationOperationConflict("主模型决策计数缺少运行绑定")
            invocation_id = response.response_records[-1].invocation_id
            for count, record in enumerate(self._journal.get(run_ref).responded_steps, start=1):
                if record.invocation_id == invocation_id:
                    return usage.model_copy(update={"model_turns": max(usage.model_turns, count)})
            raise ConversationOperationConflict("主模型决策计数缺少已存响应")
        total_tokens = response.total_tokens
        if total_tokens is None:
            total_tokens = (response.input_tokens or 0) + (response.output_tokens or 0)
        complete = (
            usage.provider_usage_complete
            and usage.model_calls is not None
            and usage.input_tokens is not None
            and usage.output_tokens is not None
            and response.input_tokens is not None
            and response.output_tokens is not None
        )
        return usage.model_copy(update={
            "provider_usage_complete": complete,
            "model_calls": usage.model_calls + 1 if complete else None,
            "model_turns": usage.model_turns + int(model_turn),
            "input_tokens": (
                usage.input_tokens + response.input_tokens
                if complete
                else None
            ),
            "output_tokens": (
                usage.output_tokens + response.output_tokens
                if complete
                else None
            ),
            "total_tokens": usage.total_tokens + total_tokens,
        })

    @staticmethod
    def _answer_submission(
        decision: FinalMessage, *, run_ref: str, principal: AuthenticatedPrincipal, turn: int,
    ) -> SubmittedFinal:
        return SubmittedFinal(
            action_id=f"final-{turn}",
            resource_ref=ResourceRef(resource_id=f"{run_ref}:final", resource_type="conversation_final",
                                     owner=principal, revision=turn),
            final=decision,
        )

    @staticmethod
    def _pending_final_candidate(inputs, trace):
        index = next((i for i in range(len(inputs) - 1, -1, -1) if isinstance(inputs[i], SubmittedFinal)), None)
        if index is None:
            return None
        if trace.steering and trace.steering[-1].after_step >= inputs[index].resource_ref.revision:
            return None
        if any(isinstance(item, (DecisionFeedback, ActionObservation)) for item in inputs[index + 1:]):
            return None
        return inputs[index].final

    def _decide(self, *, run_ref: str, source_platform: str, rejected_intervals: list[ToolCallInterval], **arguments):
        deferred = self._deferred.step(self._journal.get(run_ref)) if self._deferred is not None else None
        def current_runtime_inputs():
            return {
                "usage": self._journal.get(run_ref).usage,
                "capabilities": self._effective_capabilities(run_ref=run_ref, source_platform=source_platform),
            }

        def build(*, history_reader: LoopHistoryReader | None = None,
                  refresh_inputs: bool = False) -> LoopDecisionProjection:
            source = {**arguments, **current_runtime_inputs()} if refresh_inputs else arguments
            if deferred is not None and deferred.inputs:
                source = {**source, "inputs": (*source["inputs"], *deferred.inputs)}
            return LoopDecisionProjection(*self._build_decision_request(
                run_ref=run_ref, **source, history_reader=history_reader,
            ))

        try:
            projected = self._context_hooks.before_decision(
                run_ref, build, lambda: arguments.update(current_runtime_inputs()), self._model_client.measure_capacity,
            )
        except ModelCapacityRefused as error:
            raise self._capacity_failure(error) from error
        return self._decide_once(projected.request, projected.composition, run_ref=run_ref, usage=arguments["usage"],
                                 deferred=deferred, rejected_intervals=rejected_intervals)

    def _build_decision_request(
        self,
        *,
        run_ref,
        messages,
        capabilities,
        inputs,
        usage,
        turn_index,
        working_plan,
        history_reader: LoopHistoryReader | None = None,
    ):
        """Build the same pure projection for candidate checks and actual model calls."""
        decision_trace = self._journal.get(run_ref)
        previous_turns = self._task_turns(run_ref)
        message_indices = task_message_indices(decision_trace, previous_turns)
        inputs = self._task_inputs(previous_turns, inputs)
        tool_calls_exhausted = self._budget.tool_calls_exhausted(usage)
        action_definitions = build_model_action_definitions(capabilities,
            experiment_run=decision_trace.deployment_digest is not None,
            task_workspace=self._uses_task_bash_workspace(decision_trace),
            repeatable_tools=self._tool_handlers.repeatable_tools,
            control_actions=self._tool_handlers.control_definitions,
            answer_actions=self._answer_result.action_definitions(), prompts=self._prompts)
        wrapup = self._goal_gate(decision_trace) == "wrapup"
        if wrapup:
            action_definitions = tuple(action for action in action_definitions if action.kind == "answer_result")
        test_mode = self._answer_result.config.test_mode
        tool_step = self._tool_handlers.capture(
            project_test_mode_tools(action_definitions, enabled=test_mode), capabilities,
            prompts=self._prompts, guidance_enabled=not tool_calls_exhausted,
        )
        action_definitions = tool_step.definitions
        guidance_actions = () if tool_calls_exhausted else action_definitions
        capability_projection = model_visible_capability_policy(capabilities,
            definitions=action_definitions, prompts=self._prompts)
        prompt_name = "conversation.action"
        prompt_version = self._prompts.get(prompt_name).version
        system_content = build_interaction_system_prompt(
            capabilities,
            capability_projection=capability_projection,
            explicit_research_entry=decision_trace.deployment_digest is not None,
            prompts=self._prompts,
        )
        task_prompt = self._prompts.get("conversation.analysis.direct_task")
        system_content += task_prompt.template
        prompt_version += "+" + task_prompt.version
        for policy, version in tool_step.system_guidance:
            system_content += "\n\n" + policy
            prompt_version += "+" + version
        if self._deferred is not None:
            guidance = self._prompts.get("conversation.deferred_work")
            system_content += "\n\n" + guidance.template
            prompt_version += "+" + guidance.version
        if test_mode:
            note = self._prompts.get("conversation.test_mode")
            system_content += "\n\n" + note.template
            prompt_version += "+" + note.version
        sources = (*previous_turns, decision_trace)
        attachments = user_turn_attachments(
            sources, readable_resource_refs(decision_trace, self._journal), actions=guidance_actions, prompts=self._prompts,
        ) if any(turn.input_artifact_refs for turn in sources) else {}
        if attachments:
            prompt_version += "+" + self._prompts.get("conversation.context.attachment.text").version
            prompt_version += "+" + self._prompts.get("conversation.context.attachment.metadata").version
        visible_messages = [{"role": "system", "content": system_content}]
        for index in message_indices:
            message = messages[index].model_dump(mode="json")
            if index in attachments:
                message["content"] += "\n\n" + attachments[index]
            visible_messages.append(message)
        latest_submission_index = next((index for index in range(len(inputs) - 1, -1, -1)
                                        if isinstance(inputs[index], SubmittedFinal)), None)
        decision_inputs = tuple(
            item for index, item in enumerate(inputs)
            if not isinstance(item, SubmittedFinal) or index == latest_submission_index
        )
        visible_inputs = project_interaction_inputs(materialize_interaction_inputs(
            decision_inputs, actions=guidance_actions, prompts=self._prompts))
        reader = self._context_hooks.read_history if history_reader is None else history_reader
        history = reader(LoopHistoryInput(decision_trace, previous_turns, visible_messages, visible_inputs,
            guidance_actions, working_plan, self._prompts))
        visible_messages, model_history = history.messages, history.exchanges
        conversation_content = visible_messages[1:]
        for addition in history.prompt_additions:
            prompt_version += "+" + addition.version
            visible_messages.append({"role": "system", "content": addition.content})
        model_history = (*model_history, *(ModelRuntimeFeedback(feedback=render_interaction_input(item, prompts=self._prompts))
            for item in history.unpaired if not isinstance(item.observation, ArtifactSourceInput)))
        last_main = next(iter(reversed(decision_trace.responded_steps)), None)
        if (last_main is not None and last_main.blocked_by is not None and last_main.active_response_refs
                and not any(isinstance(exchange, ModelToolExchange)
                            and exchange.assistant == last_main.assistant for exchange in model_history)):
            visible_messages.append({"role": "system", "content": self._prompts.get("conversation.rejected_output_preface").template
                + self._model_invocations.model_response_records(run_ref, last_main)[-1].payload_json})
        runtime_notices: list[str] = []
        if wrapup:
            goal = self._session_goals.get(decision_trace.principal, decision_trace.session_id).goal
            if goal is not None and goal.id == decision_trace.goal_round.goal_id:
                spec = self._prompts.get("conversation.goal.wrapup")
                runtime_notices.append(spec.render(goal=goal.model_dump_json(by_alias=True)))
                prompt_version += "+" + spec.version
        if decision_trace.execution_restrictions:
            spec = self._prompts.get("conversation.execution_restriction.active")
            runtime_notices.append(spec.render(mode=", ".join(sorted(decision_trace.execution_restrictions))))
            prompt_version += "+" + spec.version
        step_sections: list[str] = []
        if working_plan is not None and not history.working_plan_visible:
            step_sections.append(render_working_plan_recovery(working_plan, prompts=self._prompts))
            prompt_version += "+" + self._prompts.get("conversation.plan.recovery").version
        for content, versions in tool_step.guidance:
            if content:
                step_sections.append(content)
            for version in versions:
                prompt_version += "+" + version
        if tool_calls_exhausted:
            feedback = self._prompts.get("conversation.context.tool_calls_exhausted")
            step_sections.append(feedback.template)
            prompt_version += "+" + feedback.version
        step_context = "\n\n".join(step_sections)
        if step_context or runtime_notices:
            # End-position exchanges still precede the new step message.
            step_position = len(visible_messages)
            model_history = tuple(
                exchange.model_copy(update={"before_message_index": step_position})
                if exchange.before_message_index is None else exchange
                for exchange in model_history
            )
            if step_context:
                visible_messages.append({"role": "user", "content": step_context})
            if runtime_notices:
                visible_messages.append({"role": "system", "content": "\n\n".join(runtime_notices)})
        if self._loop_feedback_providers:
            scope = ExecutionScope(principal=decision_trace.principal, session_id=decision_trace.session_id, turn_id=run_ref)
            model_history = add_loop_feedback(model_history, scope, self._loop_feedback_providers)
        request = StructuredModelRequest(
        operation="agent_interaction_turn",
        consumer_key="conversation:decision",
        version=prompt_version,
        messages=visible_messages,
        model_history=model_history,
        output_type=BaseModel,
        context_projection_ref=sealed_context_projection_ref(
            purpose="agent_interaction_turn",
            messages=visible_messages,
            model_history=model_history,
        ),
        temperature=0,
        max_tokens=self._decision_output_budget(decision_trace, usage),
        kind="tool_calling",
        action_definitions=action_definitions,
        max_output_repairs=0,
        metadata={"component": "conversation_interaction_loop", "prompt_name": prompt_name},
        )
        action_definition_chars = len(
            json.dumps(
                [item.model_dump(mode="json") for item in action_definitions],
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        composition = TurnContextComposition(
            turn_index=turn_index,
            capability_projection_chars=len(capability_projection),
            model_action_definition_chars=action_definition_chars,
            # By subtraction, so the two segments are disjoint by construction and
            # always sum to the prompt that was sent.
            system_prompt_other_chars=len(system_content) - len(capability_projection),
            conversation_messages_chars=sum(
                len(item["content"]) for item in conversation_content
            ),
            typed_inputs_chars=sum(len(addition.content) for addition in history.prompt_additions)
                              + len(step_context) + len("\n\n".join(runtime_notices)),
            native_history_chars=sum(
                sum(map(len, exchange.context_before)) +
                (len(exchange.feedback) if isinstance(exchange, ModelRuntimeFeedback) else
                 len(exchange.user_text) if isinstance(exchange, ModelUserHistoryMessage) else
                 len(json.dumps(exchange.assistant.payload, ensure_ascii=False))
                 + sum(len(result.content) for result in exchange.results)
                 + sum(map(len, exchange.runtime_feedback)))
                for exchange in model_history),
            prompt_version=self._prompts.get(prompt_name).version,
            input_tokens=None,
        )
        return request, composition, (*previous_turns, decision_trace)

    def _decide_once(self, request, composition, *, run_ref, usage, rejected_intervals: list[ToolCallInterval],
                     deferred: DeferredStep | None = None):
        provider_protocol_error = None
        try:
            response = self._generate_model(request, run_ref=run_ref, usage=usage, deferred=deferred)
        except StructuredOutputFailure as error:
            if error.response is None:
                raise
            response = error.response
            provider_protocol_error = error
        response_invocation_id = response.response_records[-1].invocation_id if response.response_records else None
        responded_steps = self._journal.get(run_ref).responded_steps
        response_record = next((record for record in reversed(responded_steps)
            if record.invocation_id == response_invocation_id), None)
        composition = composition.model_copy(update={
            "invocation_id": response_invocation_id,
            "turn_index": responded_steps.index(response_record) if response_record is not None else composition.turn_index,
            "input_tokens": response.input_tokens})
        bound_request = self._model_invocations.model_request(run_ref, response_record) if response_record is not None else request
        step = ToolStep(bound_request.action_definitions, self._prompts)
        decode_started = datetime.now(UTC)
        try:
            assistant = response.assistant_message
            invocations = response.action_invocations
            if provider_protocol_error is not None:
                if provider_protocol_error.reason_code not in {
                    "provider_action_arguments_invalid_json", "provider_action_arguments_not_object",
                }:
                    raise provider_protocol_error
                invocations = pair_native_argument_failures(assistant)
                if not invocations:
                    raise provider_protocol_error
            has_calls = bool(invocations or (assistant is not None and assistant.call_ids))
            if has_calls:
                if response_record is None:
                    raise ConversationOperationConflict("模型调用缺少已封存的主模型响应")
                accepted = {item.call_id: item for item in response_record.dispositions}

                def bind_control(definition, call_id, payload):
                    if (effect := accepted.get(call_id)) is not None:
                        return ControlToolCall(call_id, definition.name, definition.control.handler_key,
                                               None, effect.plan_waiting)
                    return self._tool_handlers.bind_control(definition, call_id, payload)

                decision = decode_model_action_invocations(invocations, step.definitions,
                    tool_binder=step.bind, control_binder=bind_control,
                    prompts=self._prompts,
                    reveal_invalid_action_field_names=self._action_diagnostics_reveal_field_names)
            else:
                try:
                    decision = self._answer_result.decode_assistant_message(assistant)
                except ValueError as error:
                    return None, response, composition, DecisionFeedback(
                        action_id="assistant_message", reason_code="answer_result_payload_invalid",
                        message=str(error), repairable_fields=("content",),
                        required_repair=self._prompts.render('conversation.service.answer_result_repair'))
            if isinstance(decision, AnswerResultInvocation):
                try:
                    decision = self._answer_result.decode_operation(decision)
                except ValueError as error:
                    return None, response, composition, DecisionFeedback(
                        action_id=response.action_invocations[0].call_id, reason_code="answer_result_payload_invalid",
                        message=str(error), repairable_fields=("arguments",),
                        required_repair=self._prompts.render('conversation.service.final_operation_repair'))
        except StructuredOutputFailure as exc:
            log_event(
                _LOGGER,
                logging.WARNING,
                "conversation.model_action_repair",
                component="conversation_interaction_loop",
                failure_stage="application_action_decode",
                operation=exc.operation,
                reason_code=exc.reason_code,
                action_name=exc.action_name,
                action_kind=exc.action_kind,
                action_field_paths=exc.field_paths or None,
                action_error_types=exc.error_types or None,
            )
            feedback = provider_action_feedback(
                exc, response.action_invocations, prompts=self._prompts,
                available_actions=tuple(action.name for action in bound_request.action_definitions))
            if response_record is not None and response_record.assistant is not None:
                controls = {item.name for item in step.definitions if item.kind != "tool" or item.control is not None}
                native_calls = response_record.assistant.payload.get("tool_calls") or ()
                rejected_intervals.extend(ToolCallInterval.settle_batch(
                    (call["id"] for call in native_calls if not isinstance(call.get("function"), dict)
                     or not isinstance(call["function"].get("name"), str) or call["function"]["name"] not in controls),
                    decode_started))
            return None, response, composition, feedback
        return decision, response, composition, None

    def _recover_model_costs(self, trace: InteractionTrace) -> InteractionTrace:
        """Reconcile immutable orphan receipts within the budget's existing scope."""
        for source in analysis_traces(trace, self._journal):
            if not any(a.decode_status is None and a.transport_error is None
                       for call in source.model_decisions for a in call.attempts):
                continue
            scope = ExecutionScope(principal=source.principal, session_id=source.session_id, turn_id=source.turn_id)
            settled = self._model_journal_call("recover_model_costs",
                self._model_invocations.recover_model_response_originals, scope)
            if source.turn_id == trace.turn_id:
                trace = settled
        return trace

    def _admit_research_model_call(self, run_ref, usage, *, main_step: bool = False):
        trace = self._recover_model_costs(self._journal.get(run_ref))
        if usage.total_tokens < trace.usage.total_tokens:
            usage = usage.model_copy(update={"total_tokens": trace.usage.total_tokens})
        if self._runtime_checkpoint is not None:
            self._runtime_checkpoint(trace)
        if self._deferred is not None and (limits := self._journal.budget_limits(parent_task(trace))) is not None:
            charge = self._journal.budget_charge(parent_task(trace))
            if (usage.total_tokens + charge.tokens >= limits.max_total_tokens
                    or (main_step and usage.model_turns + charge.steps >= limits.max_steps)
                    or datetime.now(UTC) >= limits.deadline_at):
                raise ConversationFailure("当前任务已达到共享执行额度。", reason_code="deferred_root_budget_exhausted",
                                          failure_stage="application_budget")
        rejection = self._budget.model_send_rejection(trace, usage)
        if rejection is not None:
            message = ('conversation.service.model_deadline_exceeded' if rejection == "run_deadline_exceeded"
                       else 'conversation.service.model_budget_exhausted')
            raise ConversationFailure(
                self._prompts.render(message), reason_code=rejection, failure_stage="application_budget",
            )

        if trace.bash_profile_digest is None:
            return
        if trace.bash_authorization_digest is not None:
            require_bash_authorization(trace, self._bash_authorization)
            if execution_budget(trace, self._journal).unsettled_action_ids:
                raise ConversationFailure(self._prompts.render('conversation.service.unsettled_execution'),
                    reason_code="dependency_unavailable", failure_stage="application_budget")
        if not self._experiment_model_capacity_valid:
            raise ConversationFailure(
                self._prompts.render('conversation.service.model_capacity_missing'),
                reason_code="capacity_profile_mismatch", failure_stage="model_capacity",
            )

    def _decision_output_budget(self, trace: InteractionTrace, usage: CommittedUsage) -> int:
        if self._runtime_checkpoint is not None:
            return max(1, min(32_768, self._budget.remaining_model_tokens(trace, usage)))
        if self._deferred is not None and (limits := self._journal.budget_limits(parent_task(trace))) is not None:
            charge = self._journal.budget_charge(parent_task(trace))
            return max(1, min(32_768, limits.max_total_tokens - usage.total_tokens - charge.tokens))
        return 32_768

    def _model_journal_call(self, operation, callback, *args, **kwargs):
        """Classify IO at the model invocation recording boundary."""
        try:
            return callback(*args, **kwargs)
        except (OSError, ConversationOperationConflict) as error:
            raise ConversationFailure(self._prompts.render('conversation.service.model_journal_incomplete'),
                reason_code="runtime_failure", failure_stage="application_persistence",
                operation=operation) from error

    def _generate_model(self, request, *, run_ref, usage, deferred: DeferredStep | None = None):
        if request.consumer_key is None:
            request = replace(request, consumer_key=request.context_projection_ref)
        try:
            trace = self._journal.get(run_ref)
            scope = ExecutionScope(principal=trace.principal, turn_id=run_ref, session_id=trace.session_id)
            request, continuation = self._model_journal_call(request.operation, self._model_invocations.begin_model_invocation,
                                                             scope, request, deferred=deferred)
            try:
                response = self._model_client.generate(request,
                    response_sink=self._model_invocations.recorder(scope, continuation.invocation_id),
                    continuation=continuation,
                    before_send=lambda: self._admit_research_model_call(run_ref, self._journal.get(run_ref).usage,
                        main_step=request.operation == "agent_interaction_turn"))
            except (ModelCapacityRefused, ModelInvocationUnavailable, StructuredOutputFailure) as failure:
                self._model_journal_call(request.operation, self._model_invocations.finish_model_invocation, scope, continuation.invocation_id,
                    response=getattr(failure, "response", None), failure=failure)
                raise
            self._model_journal_call(request.operation, self._model_invocations.finish_model_invocation, scope, continuation.invocation_id, response=response)
            return response
        except ModelCapacityRefused as error:
            raise self._capacity_failure(error) from error
        except ModelInvocationUnavailable as exc:
            if not exc.provider_response_complete:
                trace = self._journal.get(run_ref)
                self._journal.update(ExecutionScope(principal=trace.principal, turn_id=run_ref,
                    session_id=trace.session_id), lambda latest: latest.model_copy(update={
                        "revision": latest.revision + 1, "usage": latest.usage.model_copy(update={
                            "provider_usage_complete": False, "model_calls": None,
                            "input_tokens": None, "output_tokens": None})}))
            raise self._model_failure(
                exc,
                message=self._prompts.render('conversation.service.model_request_failed'),
                failure_stage="provider_request",
                component=str(request.metadata.get("component", "conversation")),
            ) from exc
        except StructuredOutputFailure as exc:
            if request.kind == "tool_calling" and exc.response is not None:
                raise
            raise self._model_failure(
                exc,
                message=self._prompts.render('conversation.service.model_output_invalid'),
                failure_stage=(
                    "provider_action_decode"
                    if request.kind == "tool_calling"
                    else "provider_structured_decode"
                ),
                component=str(request.metadata.get("component", "conversation")),
            ) from exc
        except Exception as error:
            if getattr(error, "model_response_recording_failed", False):
                raise ConversationFailure(self._prompts.render('conversation.service.model_response_record_incomplete'),
                    reason_code="runtime_failure", failure_stage="application_persistence",
                    operation=request.operation) from error
            raise

    def _capacity_failure(self, error: ModelCapacityRefused) -> ConversationFailure:
        return ConversationFailure(
            self._prompts.render('conversation.service.model_capacity_refused'),
            reason_code=error.reason_code, failure_stage="model_capacity", operation=error.operation,
            retryable=False, response=error.response, prior_responses=error.prior_responses,
        )

    @staticmethod
    def _model_failure(
        error: ModelInvocationUnavailable | StructuredOutputFailure,
        *,
        message: str,
        failure_stage: ConversationFailureStage,
        component: str,
    ) -> ConversationFailure:
        if isinstance(error, ModelInvocationUnavailable):
            if error.provider_response_complete and error.response is None:
                raise ValueError("完整模型拒绝缺少实际响应，不能据此确认消费")
            unavailable = ConversationFailure(
                message,
                reason_code=error.category,
                failure_stage=failure_stage,
                operation=error.operation,
                provider_host=error.provider_host,
                provider_status_code=error.status_code,
                provider_diagnostics=error.diagnostics,
                provider_response_complete=error.provider_response_complete,
                retryable=error.retryable,
                response=error.response,
                prior_responses=error.prior_responses,
            )
        else:
            unavailable = ConversationFailure(
                message,
                reason_code=error.reason_code,
                failure_stage=failure_stage,
                operation=error.operation,
                action_name=error.action_name,
                action_kind=error.action_kind,
                field_paths=error.field_paths,
                error_types=error.error_types,
                provider_response_complete=bool(error.response is not None or error.prior_responses),
                response=error.response,
                prior_responses=error.prior_responses,
            )
        ConversationService._log_model_failure(
            unavailable,
            component=component,
        )
        return unavailable

    @staticmethod
    def _log_model_failure(
        error: ConversationFailure,
        *,
        component: str,
    ) -> None:
        log_event(
            _LOGGER,
            logging.WARNING,
            "conversation.model_failure",
            component=component,
            failure_stage=error.failure_stage,
            operation=error.operation,
            reason_code=error.reason_code,
            provider_host=error.provider_host,
            provider_status_code=error.provider_status_code,
            provider_response_complete=error.provider_response_complete or None,
            provider_diagnostics=(error.provider_diagnostics.model_dump(exclude_none=True)
                                  if error.provider_diagnostics else None),
            retryable=error.retryable,
            action_name=error.action_name,
            action_kind=error.action_kind,
            action_field_paths=error.field_paths or None,
            action_error_types=error.error_types or None,
        )

    def _effective_capabilities(self, *, run_ref: str, source_platform: str) -> EffectiveCapabilities:
        trace = self._journal.get(run_ref)
        principal = trace.principal
        tools = list(self._tool_handlers.local_capabilities(trace, source_platform))
        if self._tool_port is not None:
            for candidate in self._tool_port.list_interaction_tools(
                principal=principal, source_platform=source_platform,
            ):
                if not self._tool_profile.enables(candidate.group):
                    continue
                if not self._durable_tools.allows(candidate.name, trace):
                    continue
                tool = EffectiveToolCapability(
                    name=candidate.name,
                    description=candidate.description,
                    input_schema=self._durable_tools.model_input_schema(candidate.name, candidate.input_schema),
                    strict=candidate.strict,
                    model_integer_string_fields=candidate.model_integer_string_fields,
                    read_only=candidate.read_only,
                    planning_safe=candidate.planning_safe,
                    safely_retryable=candidate.safely_retryable,
                    emits_verified_artifact=candidate.emits_verified_artifact,
                    binding=candidate.binding,
                    concurrency=candidate.concurrency,
                    tool_loading=candidate.tool_loading,
                )
                projected = self._tool_handlers.project(tool, trace, source_platform)
                if projected is not None:
                    tools.append(projected)
        task_receipts = self._task_inputs(self._task_turns(run_ref), trace.inputs)
        restrictions = trace.execution_restrictions
        if "read_only" in restrictions and self._deferred is not None:
            tools = [tool.model_copy(update={"read_only": True}) if tool.name in DEFERRED_CONTROLS else tool
                     for tool in tools]
        tools = [tool for tool in tools if self._restriction_allows(trace, tool.name, read_only=tool.read_only,
                                                                    planning_safe=tool.planning_safe)]
        if self._tool_access is not None:
            tools = [tool for tool in tools if self._tool_access(trace, tool.name, None)]
        exposed_tools, mcp_directories = self._tool_handlers.project_loaders(
            tools, (item for item in task_receipts if isinstance(item, ActionObservation)),
        )
        return EffectiveCapabilities(
            tools=exposed_tools,
            mcp_directories=mcp_directories,
        )

    def _task_inputs(self, previous, inputs):
        inherited = [*task_observations(previous)]
        known_refs = set(input_resource_refs(inputs))
        for source in previous:
            for item in source.inputs:
                if isinstance(item, ArtifactSourceInput) and item.resource.resource_ref not in known_refs:
                    inherited.append(item)
                    known_refs.add(item.resource.resource_ref)
        current_ids = {item.action_id for item in inputs if isinstance(item, ActionObservation)}
        return (*(item for item in inherited
                  if not isinstance(item, ActionObservation) or item.action_id not in current_ids), *inputs)

    def _task_turns(self, run_ref: str) -> tuple[InteractionTrace, ...]:
        trace = self._journal.get(run_ref)
        return prior_analysis_turns(trace, task_traces(trace, self._journal))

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

    def _uses_task_bash_workspace(self, trace: InteractionTrace) -> bool:
        return self._tool_profile.enables("files_and_artifacts") and self._durable_tools.bash_input_scope(trace) == "task"

    @staticmethod
    def _restriction_allows(trace: InteractionTrace, name: str, *, read_only: bool, planning_safe: bool) -> bool:
        restrictions = trace.execution_restrictions
        report_goal_status = trace.goal_round is not None and name == "update_goal"
        return ("paused" not in restrictions and ("read_only" not in restrictions or read_only or report_goal_status)
                and ("plan_review" not in restrictions or planning_safe))

    def _dispatch_boundary(self, trace: InteractionTrace, action: ToolCallProposal) -> DecisionFeedback | None:
        gate = self._goal_gate(trace)
        # A terminal update may have committed before its original tool receipt.
        # Only the goal service can replay that exact invocation and payload.
        if gate == "superseded" or (gate == "wrapup" and action.tool_name != "update_goal"):
            return DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                reason_code="goal_round_inactive", message=self._prompts.get("conversation.goal.round_superseded").template)
        if not self._restriction_allows(trace, action.tool_name, read_only=action.read_only, planning_safe=action.planning_safe):
            return DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                reason_code="execution_restricted", message=self._prompts.render(
                    "conversation.execution_restriction.active", mode=", ".join(sorted(trace.execution_restrictions))))
        return None

    def _execute_actions(
        self,
        actions: tuple[ToolCallProposal, ...],
        *,
        session_id,
        run_ref,
        principal,
        owner,
        source_platform,
        origin: ModelToolOrigin,
        usage,
        committed_action_ids,
        committed_inputs,
        plan_step_id,
        track_dispatch: bool = False,
        duplicate_await: bool = False,
        earlier_requests: tuple[ToolCallProposal, ...] = (),
    ):
        denied: dict[str, _ActionResult] = {}

        def reject(feedback: DecisionFeedback, started_at: datetime) -> None:
            named = self._name_action_feedback(feedback, actions)
            denied[feedback.action_id] = _ActionResult.rejection(named, started_at)

        for action in actions:
            started_at = datetime.now(UTC)
            feedback = self._admit(
                action,
                run_ref=run_ref,
                source_platform=source_platform,
                origin=origin,
                usage=usage,
                committed_action_ids=committed_action_ids,
                committed_inputs=committed_inputs,
            )
            if feedback is not None:
                reject(feedback, started_at)
        batch_check_started = datetime.now(UTC)
        if duplicate_await:
            for action in actions:
                if action.tool_name == AWAIT_RESULTS and action.action_id not in denied:
                    reject(DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                        reason_code="duplicate_await_results", message="每一步只能用一次 await_results，可以一次传入多个工作引用。"),
                        batch_check_started)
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
        runnable, budget_feedback = self._budget.allocate_actions(accepted, usage, prompts=self._prompts)
        for feedback in budget_feedback:
            reject(feedback, allocation_started)
        context = (
            session_id,
            run_ref,
            principal,
            owner,
            source_platform,
        )
        dispatched_ids = set()
        dispatch_markers: dict[str, ToolCallInterval] = {}

        def accept_request(action, started_at):
            trace = self._journal.get(run_ref)
            feedback = self._dispatch_boundary(trace, action)
            if feedback is not None:
                return feedback
            dispatched_ids.add(action.action_id)
            if not isinstance(action, ToolCallProposal):
                return
            policy = self._durable_tools.policy(action.tool_name)
            if policy is not None:
                policy.accept(
                    self._tool_step_call(action, trace, source_platform, origin),
                    plan_step_id=plan_step_id,
                )
            elif track_dispatch and not action.read_only:
                handler = self._tool_handlers.resolve(action.handler_key)
                marker = ToolCallInterval(call_id=action.action_id, started_at=started_at,
                                          local_handler=handler is not None and handler.local)
                self._journal.update(
                    self._tool_step_call(action, trace, source_platform, origin).scope,
                    lambda current: current.model_copy(update={
                        "revision": current.revision + 1,
                        "model_decisions": update_decisions(
                            current, inputs=current.inputs, step_no=current.current_step_no,
                            tool_intervals=(marker,),
                        ),
                    }),
                )
                dispatch_markers[action.action_id] = marker
        executed, parallel_batches = self._dispatch_action_batches(
            runnable, context, origin=origin, before_dispatch=accept_request,
        )
        usage = usage.model_copy(
            update={
                "tool_calls": usage.tool_calls
                + sum(isinstance(item, ToolCallProposal) and item.action_id in dispatched_ids for item in runnable),
                "agent_calls": usage.agent_calls + sum(
                    isinstance(item.interaction_input, ActionObservation) and item.interaction_input.status == "succeeded"
                    and isinstance(item.interaction_input.payload.get("data"), dict)
                    and "activation_ref" in item.interaction_input.payload["data"] for item in executed
                ),
            }
        )
        by_id = {item.action_id: item for item in executed} | denied
        for action in actions:
            item = by_id[action.action_id]
            if (marker := dispatch_markers.get(action.action_id)) is not None and item.interval is not None:
                item = replace(item, interval=marker.model_copy(update={"settled_at": item.interval.settled_at}))
            if isinstance(item.interaction_input, ActionObservation):
                item = replace(item, interaction_input=item.interaction_input.model_copy(
                    update={"plan_step_id": plan_step_id, "planning_safe_at_dispatch": action.planning_safe},
                ))
            by_id[action.action_id] = item
        return [by_id[call.action_id] for call in actions], usage, parallel_batches

    @staticmethod
    def _step_request_digest(action: ToolCallProposal) -> str:
        return canonical_digest({"tool_name": action.tool_name, "binding": action.binding.model_dump(mode="json"),
                                 "arguments": action.arguments})

    def _dispatch_action_batches(self, actions, context, *, origin: ModelToolOrigin, before_dispatch=None):
        executed = []
        parallel_batches = []
        remaining = iter(actions)
        action = next(remaining, None)
        limit = self._budget.limits.max_concurrency
        while action is not None:
            group = [action]
            if limit > 1 and self._safe_for_concurrency(action):
                action = next(remaining, None)
                while action is not None and len(group) < limit and self._safe_for_concurrency(action):
                    group.append(action)
                    action = next(remaining, None)
            else:
                action = next(remaining, None)

            starts = {item.action_id: datetime.now(UTC) for item in group if isinstance(item, ToolCallProposal)}

            def settled(result):
                if result.action_id not in starts:
                    return result
                return replace(result, interval=ToolCallInterval(
                    call_id=result.action_id, started_at=starts[result.action_id], settled_at=datetime.now(UTC),
                    local_handler=result.local_handler,
                ))

            if before_dispatch is not None:
                allowed = []
                for item in group:
                    feedback = before_dispatch(item, starts[item.action_id])
                    if feedback is None:
                        allowed.append(item)
                    else:
                        executed.append(settled(_ActionResult(item.action_id, feedback)))
                group = allowed
                if not group:
                    continue
            if len(group) == 1:
                results = (settled(self._execute_one(
                    group[0], context, origin=origin,
                )),)
            else:
                with ThreadPoolExecutor(max_workers=len(group)) as pool:
                    futures = tuple(pool.submit(
                        self._execute_one, item, context, origin=origin,
                    ) for item in group)
                    results = tuple(settled(future.result()) for future in futures)
                parallel_batches.append(tuple(item.action_id for item in group))
            executed.extend(results)
            if action is not None and any(
                isinstance(result.interaction_input, ActionObservation)
                and result.interaction_input.payload.get("dispatch_settled") is False
                for result in results
            ):
                skip_started = datetime.now(UTC)
                executed.extend(_ActionResult.rejection(DecisionFeedback(
                    action_id=item.action_id, reason_code="prior_dispatch_unsettled",
                    message=self._prompts.get("conversation.dispatch.unsettled").template,
                    immutable_fields=("action_id",),
                ), skip_started) for item in (action, *remaining))
                break
        return executed, parallel_batches

    @staticmethod
    def _committed_call_ids(trace: InteractionTrace) -> frozenset[str]:
        return frozenset((*trace.execution_order, *(item.action_id for item in trace.accepted_tool_requests),
            *(item.call_id for decision in trace.responded_steps if decision.step_no < trace.current_step_no
              for item in decision.dispositions)))

    def _duplicate_call_feedback(self, call_id: str, *, action_name: str = "") -> DecisionFeedback:
        return DecisionFeedback(action_id=call_id, action_name=action_name, reason_code="duplicate_action_id",
            message=self._prompts.render("conversation.service.duplicate_call_id", call_id=call_id),
            immutable_fields=("action_id", "kind"),
            required_repair=self._prompts.get("conversation.service.duplicate_call_repair").template)

    def _admit(
        self, action, *, run_ref, source_platform, origin: ModelToolOrigin, usage: CommittedUsage,
        committed_action_ids, committed_inputs,
    ):
        if isinstance(action, ToolCallProposal):
            feedback = self._durable_tools.permission_feedback(action, run_ref=run_ref)
            if feedback is not None:
                return feedback
        if action.action_id in committed_action_ids:
            return self._duplicate_call_feedback(action.action_id)
        if isinstance(action, ToolCallProposal):
            trace = self._journal.get(run_ref)
            if self._tool_access is not None and not self._tool_access(trace, action.tool_name, action.arguments):
                return DecisionFeedback(action_id=action.action_id, reason_code="capability_missing",
                    message="该工具或目标超出当前任务授权范围。", disposition="fail_closed")
            handler = self._tool_handlers.resolve(action.handler_key)
            if action.handler_key is not None and handler is None:
                return self._unavailable_tool_handler(action)
            if handler is not None and handler.prepare_confirmation is not None:
                return self._budget.action_limit_feedback(action, prompts=self._prompts) if self._budget.tool_calls_exhausted(usage) else self._unavailable_tool_handler(action)
            recorded_dispatch = next((item for item in trace.mcp_write_dispatches
                                      if item.action_id == action.action_id), None)
            if recorded_dispatch is not None:
                if recorded_dispatch.origin != origin:
                    return self._duplicate_call_feedback(action.action_id)
                return None
            if handler is None or not handler.local:
                feedback = self._validate_tool_binding(action)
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
                    message=self._prompts.get("conversation.service.artifact_refetch").template,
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

    def _validate_tool_binding(self, action: ToolCallProposal) -> DecisionFeedback | None:
        if self._tool_port is None:
            return DecisionFeedback(
                action_id=action.action_id,
                reason_code="capability_missing",
                message=f"Tool {action.tool_name!r} is not currently available.",
                repairable_fields=("tool_name", "arguments"),
                immutable_fields=("action_id",),
                required_repair="Choose an available tool or explain the capability limitation.",
            )
        validation = self._tool_port.validate_interaction_call(
            action.tool_name,
            action.arguments,
            expected_binding=action.binding,
        )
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

    @staticmethod
    def _safe_for_concurrency(action: ToolCallProposal) -> bool:
        return action.concurrency == "parallel"

    def _fit_observation_payload(
        self,
        payload: dict[str, Any],
        *,
        capability_id: str,
        execution_scope: ExecutionScope,
        result_contract: ToolResultContract[Any] = JSON_TOOL_RESULT,
        fallback_data: dict[str, JsonValue] | None = None,
        text_prefix: str | None = None,
    ) -> tuple[dict[str, Any], ToolResultView | None]:
        def save_original(content: str) -> ResourceRef:
            if self._artifact_port is None:
                raise RuntimeError("Tool output storage is unavailable")
            return self._artifact_port.write_tool_output(
                execution_scope=execution_scope, capability_id=capability_id, content=content,
            )

        return prepare_tool_result(
            payload, contract=result_contract, save_original=save_original,
            fallback_data=fallback_data, text_prefix=text_prefix,
        )

    def _execute_one(self, action, context, *, origin: ModelToolOrigin, recovering: bool = False):
        session_id, run_ref, principal, owner, source_platform = context
        execution_scope = ExecutionScope(
            principal=principal,
            turn_id=run_ref,
            session_id=session_id,
            task_id=action.action_id,
        )
        if isinstance(action, ToolCallProposal):
            trace = self._journal.get(run_ref)
            trace.require_tool_decision(origin, action.action_id)
            durable = self._durable_tools.policy(action.tool_name)
            feedback = self._dispatch_boundary(trace, action)
            if feedback is not None and not (
                recovering and durable is not None and durable.can_read_existing_execution(trace, action.action_id)
            ):
                accepted = next((item for item in trace.accepted_tool_requests if item.action_id == action.action_id), None)
                return _ActionResult(action.action_id, ActionObservation(kind="tool_result",
                    action_id=action.action_id, capability_id=action.tool_name, status="cancelled",
                    execution_request_digest=accepted.request_digest if accepted is not None else None,
                    evidence_eligible=False, payload={"ok": False, "error": feedback.message}))
            call = ToolStepCall(action, execution_scope, source_platform, origin)
            handler = self._tool_handlers.resolve(action.handler_key)
            if action.handler_key is not None and handler is None:
                return _ActionResult(action.action_id, self._unavailable_tool_handler(action))
            if handler is not None and handler.execute is not None:
                return _ActionResult(action.action_id, handler.execute(call), local_handler=handler.local)
            request_digest = canonical_digest({"tool_name": action.tool_name, "arguments": action.arguments})
            mcp_write = (
                action.binding.remote_name is not None and not action.read_only
            )
            if mcp_write and not begin_mcp_write_dispatch(
                self._journal,
                execution_scope,
                MCPWriteDispatch(action_id=action.action_id, origin=origin, tool_name=action.tool_name,
                                 request_digest=request_digest, binding=action.binding),
            ):
                return _ActionResult(action.action_id, ActionObservation(
                    kind="tool_result", action_id=action.action_id, capability_id=action.tool_name,
                    status="unknown", evidence_eligible=False, execution_request_digest=request_digest,
                    payload={"ok": False, "error_kind": "unknown", "error": self._prompts.get("mcp.write.unknown").template},
                ))
            result_contract = JSON_TOOL_RESULT
            result = durable.dispatch_rejection(trace, action.action_id) if durable is not None else None
            if result is None:
                result_contract = self._tool_port.interaction_result_contract(
                    action.tool_name, expected_binding=action.binding,
                )
                current = self._journal.get(run_ref)
                result = self._tool_port.invoke_interaction(
                    action.tool_name,
                    action.arguments,
                    execution_scope=execution_scope,
                    tool_call_id=action.action_id,
                    origin=origin,
                    source_platform=source_platform,
                    allowed_resource_refs=readable_resource_refs(current, self._journal),
                    expected_binding=action.binding,
                    accepted_request_digest=durable.accepted_digest(current, call) if durable is not None else None,
                )
            execution_succeeded = result.get("ok") is True
            if durable is not None and execution_succeeded:
                durable.record_success(execution_scope, action.action_id, result)
            presentation = (handler.present(call, result) if handler is not None and handler.present is not None
                            else ToolPresentation(result))
            result = presentation.payload
            succeeded = result.get("ok") is True
            fitted, result_view = self._fit_observation_payload(
                result, capability_id=action.tool_name, execution_scope=execution_scope,
                result_contract=result_contract,
                fallback_data=presentation.fallback_data, text_prefix=presentation.text_prefix,
            )
            status = "succeeded" if succeeded else "unknown" if result.get("error_kind") == "unknown" else "failed"
            if durable is not None and not succeeded:
                execution = durable.execution_record(self._journal.get(run_ref), action.action_id)
                if execution is not None and execution.receipt is not None and execution.receipt.status == "unknown":
                    status = "unknown"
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
            )
            if durable is not None and not execution_succeeded:
                durable.record_failure(execution_scope, observation)
            return _ActionResult(action.action_id, observation)
    def _budget_exhausted(
        self,
        session_id,
        run_ref,
        principal,
        messages,
        inputs,
        usage,
        execution_order,
        concurrent_batches,
        context_composition,
        working_plan=None,
        *,
        actions: tuple[ToolCallProposal, ...] = (),
        rejected_intervals: tuple[ToolCallInterval, ...] = (),
    ):
        message = self._prompts.render("conversation.service.execution_budget_limitation")
        inputs.extend(DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                                       reason_code="budget_exhausted", message=message, disposition="fail_closed")
                      for action in actions)
        rejected_intervals += ToolCallInterval.settle_batch(
            (action.action_id for action in actions), datetime.now(UTC),
        )
        return self._fail_closed_limitation(
            session_id,
            run_ref,
            principal,
            messages,
            inputs,
            usage,
            execution_order,
            concurrent_batches,
            context_composition,
            working_plan=working_plan,
            message=message,
            tool_intervals=rejected_intervals,
        )

    def _fail_closed_limitation(
        self,
        session_id,
        run_ref,
        principal,
        messages,
        inputs,
        usage,
        execution_order,
        concurrent_batches,
        context_composition,
        *,
        message,
        working_plan=None,
        tool_intervals: tuple[ToolCallInterval, ...] = (),
    ):
        final = FinalMessage(disposition="limitation", segments=(ConversationAnswerSegment(text=message),))
        while True:
            try:
                self._commit(
                    run_ref, principal, messages, inputs, usage, execution_order, concurrent_batches,
                    context_composition, final_message=final, working_plan=working_plan,
                    tool_intervals=tool_intervals,
                )
                break
            except ConversationSteeringPending:
                # No further model call is permitted on a limitation path.
                self._claim_steering(ExecutionScope(
                    principal=principal, turn_id=run_ref, session_id=session_id,
                ))
        return ConversationTurnView(
            turn_id=run_ref,
            session_id=session_id,
            disposition="limitation",
            resources=self._deferred_delivery_resources(self._journal.get(run_ref)),
            message=ConversationMessage(
                role="assistant",
                content=final.message,
            ),
            working_plan=working_plan,
        )

    def _commit(
        self,
        run_ref,
        principal,
        messages,
        inputs,
        usage,
        execution_order,
        concurrent_batches,
        context_composition,
        final_message=None,
        working_plan=None,
        model_response=None,
        call_dispositions=(),
        tool_intervals: tuple[ToolCallInterval, ...] = (),
        deferred_wait=None,
        consume_step: bool = True,
    ):
        prior = self._journal.get(run_ref)
        if prior is None:
            raise ConversationOperationNotFound("interaction run not found")
        updates = {"total_tokens": max(prior.usage.total_tokens, usage.total_tokens)}
        for name in ("model_calls", "input_tokens", "output_tokens"):
            old, new = getattr(prior.usage, name), getattr(usage, name)
            updates[name] = None if old is None or new is None else max(old, new)
        updates["provider_usage_complete"] = prior.usage.provider_usage_complete and usage.provider_usage_complete
        usage = usage.model_copy(update=updates)
        self._append_artifact_sources(run_ref, inputs)
        step_no = prior.current_step_no
        if model_response is None:
            main = next((record for record in reversed(prior.model_decisions)
                         if record.step_no == step_no and record.assistant is not None), None)
            if (main is not None and len(main.assistant.call_ids) == 1
                    and any(action.kind == "answer_result" for action in self._model_invocations.model_request(run_ref, main).action_definitions
                            if action.name == main.assistant.payload["tool_calls"][0].get("function", {}).get("name"))
                    and (any(isinstance(item, SubmittedFinal) for item in inputs[main.input_start:])
                         or final_message is not None)
                    and not any(isinstance(item, DecisionFeedback) for item in inputs[main.input_start:])
                    and not main.dispositions):
                call_dispositions = (*call_dispositions, ModelCallDisposition(
                    call_id=main.assistant.call_ids[0], operation="answer_result", status="accepted"))
        # Bind feedback to the model step that produced the rejected action.
        for index in range(len(prior.inputs), len(inputs)):
            item = inputs[index]
            if isinstance(item, DecisionFeedback):
                inputs[index] = item.model_copy(
                    update={"decision_turn": step_no or None}
                )
        next_trace = InteractionTrace.model_validate({
            **dict(prior),
            "revision": prior.revision + 1,
            "turn_id": run_ref,
            "principal": principal,
            "messages": tuple(messages),
            "inputs": tuple(inputs),
            "usage": usage,
            "execution_order": tuple(execution_order),
            "concurrent_batches": tuple(concurrent_batches),
            "context_composition": tuple(context_composition),
            "model_decisions": tuple(record.consume()
                if consume_step and record.status != "pending" and record.step_no is not None and record.step_no <= step_no and (
                    final_message is not None or record.blocked_by is not None
                    or len(inputs) > record.input_start
                    or (record.assistant is not None and bool(record.assistant.call_ids)
                        and len(record.assistant.call_ids) == len(record.dispositions)))
                else record for record in update_decisions(prior, inputs=inputs, step_no=step_no,
                response=model_response, dispositions=call_dispositions, tool_intervals=tool_intervals)),

            "final_message": final_message,
            "timing": prior.timing.finish() if final_message is not None and prior.timing else prior.timing,
            "working_plan": working_plan if working_plan is not None else prior.working_plan,
        })
        try:
            if deferred_wait is not None:
                def commit_wait(current: InteractionTrace, ready: bool) -> InteractionTrace:
                    recorded = tuple(item.model_copy(update={"payload": {**item.payload, "data": {
                        **item.payload["data"], "wait_status": "ready" if ready else "registered",
                    }}}) if isinstance(item, ActionObservation) and item.capability_id == AWAIT_RESULTS
                        and item.status == "succeeded" else item for item in next_trace.inputs[len(current.inputs):])
                    return next_trace.model_copy(update={"inputs": (*current.inputs, *recorded)})

                self._journal.register_wait(ExecutionScope(principal=principal, turn_id=run_ref, session_id=prior.session_id),
                    parent_task(prior), deferred_wait, commit_wait)
            else:
                self._journal.put(next_trace)
        except ConversationSteeringPending:
            self._journal.put(next_trace.model_copy(update={
                "final_message": None,
                "timing": prior.timing,
                "working_plan": prior.working_plan,
            }))
            raise


__all__ = [
    "ConversationEventListener",
    "ConversationOperationConflict",
    "ConversationOperationNotFound",
    "ConversationService",
    "ConversationFailure",
    "InMemoryInteractionJournal",
]
