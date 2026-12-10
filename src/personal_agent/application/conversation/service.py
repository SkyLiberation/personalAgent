from __future__ import annotations

from personal_agent.kernel.contracts.answer_result import ConversationAnswerSegment
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from functools import partial
import json
from collections.abc import Callable
import logging
from typing import Any, Literal

from pydantic import BaseModel, JsonValue

from personal_agent.capabilities.contracts.model import (
    ModelInvocationContinuation,
    ModelInvocationUnavailable,
    ModelCapacityRefused,
    ModelSelectionUnavailable,
    PreparedModelCall,
    SessionModelCatalog,
    StructuredOutputFailure,
    StructuredModelClient,
    StructuredModelRequest,
    StructuredModelResponse,
)
from personal_agent.capabilities.contracts.model_failure import ModelRetryPending
from personal_agent.capabilities.model_resolution import ModelInvocationDenied
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.application.retrieval_experiment.models import (
    PublishedExperimentResult, RetrievalDeployment,
)
from personal_agent.application.bash_execution.models import BashExecutionAuthorization
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.application.artifacts.models import ArtifactResourceItem
from personal_agent.application.retrieval_experiment.delivery import DeliveryIncomplete
from .research_delivery import ResearchExperimentCompletionUseCase
from .artifact_sources import delivery_resource_items, input_resource_refs, trace_resource_refs
from .analysis_tasks import analysis_traces, task_observations, task_traces
from .resource_projection import readable_resource_refs
from .history_models import InvocationHistoryBinding
from .model_history import (
    LoopFeedbackProvider, LoopHistoryReader,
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
from .budget import ConversationBudget, deadline_elapsed, execution_budget
from .decision_request import DecisionRequestBuilder
from .turn_timing import TurnTiming
from .session_goal import GoalRoundSource, SessionGoalService
from .session_inbox import submitted_turn_id
from .execution_records import begin_mcp_write_dispatch
from .model_invocations import ConversationModelInvocations, InMemoryModelInvocationOriginals, ModelInvocationOriginals
from .bash_authorization import delegated_bash_parent, require_bash_authorization
from .answer_results import DirectAnswerResult
from .artifact_read_tool import offloaded_resources
from .skill_tool import SkillToolContribution
from .tool_step import ToolPresentation, ToolStep, ToolStepCall, ToolStepHandlerFactory
from .durable_tools import ConversationDurableTools
from .deferred_runtime import DeferredConversation, DeferredStep, parent_task
from .deferred_controls import DEFERRED_CONTROLS
from .deferred_results import AWAIT_RESULTS, DEFERRED_CLOSED_TEXT, WAITING_TEXT, can_finish_with_jobs, result_owner
from .job_result_turns import JobResultTurns
from .mcp_loading import MCP_LOAD_HANDLER
from .tool_admission import turn_allows_tool
from personal_agent.kernel.contracts.answer_result import AnswerProtocolVersion, AnswerResultConfig
from .control_tools import CLARIFICATION_TOOL, ControlToolCall, ControlToolContext, ControlToolResult
from .user_questions import ClarificationReply, UserQuestion
from .interaction_views import PendingInteraction, pending_interaction
from .model_actions import (
    DecodedToolBatch,
    pair_native_argument_failures,
    provider_action_feedback,
    decode_model_action_invocations,
)
from .errors import (
    ConversationDeferredPending,
    ConversationFailureStage,
    ConversationInputError,
    ConversationModelRetryWaiting,
    ConversationOperationConflict,
    ConversationOperationNotFound,
    ConversationFailure,
    ConversationTurnPending,
    ConversationTurnBlocked,
    ConversationSteeringPending,
    ConversationWriterBusy,
    ModelPredecessorResponseAvailable,
    provider_failure_message,
)
from .approvals import ApprovalDecision, ApprovalDecisionReceipt
from .mcp_approvals import MCPApprovalOperation, admit_mcp_approval
from .workspace_changes import (
    WORKSPACE_RECEIPT_TEXT,
    WorkspaceChangeService, settle_unavailable_workspace,
)
from .journal import (
    InMemoryInteractionJournal,
)
from .models import (
    OFFLOADED_OUTPUT_REFETCH,
    ModelCallDisposition,
    ActionObservation,
    ArtifactSourceInput,
    CommittedUsage,
    ConversationMessage,
    DelegatedTurnSource,
    TurnInputSource,
    WebFollowupSource,
    ConversationSessionSummary,
    ConversationTurnView,
    DecisionFeedback,
    ToolRejection,
    EffectiveCapabilities,
    EffectiveToolCapability,
    FinalMessage,
    AnswerResultInvocation,
    SubmittedFinal,
    InteractionTrace,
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
from .plan_mode import PlanModeState, direct_user_task as plan_review_available
from .plan_mode_tools import required_plan_review_feedback
from .todo import TodoSnapshot, TodoVersionRef
from .todo_tools import active_todo_item, todo_for_turn


_LOGGER = logging.getLogger(__name__)

DecisionPreparer = Callable[[InteractionTrace], None]

@dataclass(frozen=True, slots=True)
class _ActionResult:
    action_id: str
    interaction_input: ActionObservation | DecisionFeedback
    interval: ToolCallInterval | None = None

    @classmethod
    def rejection(cls, feedback: DecisionFeedback, started_at: datetime,
                  pending: ToolCallInterval | None = None) -> "_ActionResult":
        settled_at = datetime.now(UTC)
        interval = (pending.settle(settled_at) if pending is not None
                    else ToolCallInterval(call_id=feedback.action_id, started_at=started_at, settled_at=settled_at))
        return cls(feedback.action_id, feedback.before_dispatch(), interval)


class ConversationService:
    """Canonical non-durable ReAct loop for an ordinary user interaction."""

    def __init__(
        self,
        model_client: StructuredModelClient | None,
        *,
        session_model_catalog: SessionModelCatalog | None = None,
        interaction_channel_available: Callable[[AuthenticatedPrincipal, str], bool] | None = None,
        tool_handlers_factory: ToolStepHandlerFactory,
        durable_tools: ConversationDurableTools,
        deferred: DeferredConversation | None = None,
        tool_access: Callable[[InteractionTrace, str, dict | None], bool] | None = None,
        runtime_checkpoint: Callable[[InteractionTrace], None] | None = None,
        session_goals: SessionGoalService | None = None,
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
        prompts: PromptCatalog = DEFAULT_PROMPTS,
    ) -> None:
        if (journal is None) != (model_originals is None):
            raise ValueError("Conversation Journal and model originals must be configured together")
        self._model_client = model_client
        self._session_model_catalog = session_model_catalog
        self._interaction_channel_available = interaction_channel_available or (lambda principal, platform: False)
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
        self._decision_preparers: tuple[DecisionPreparer, ...] = ()
        self._loop_feedback_providers: tuple[LoopFeedbackProvider, ...] = ()
        self._workspace_changes = workspace_changes
        self._action_diagnostics_reveal_field_names = (
            action_diagnostics_reveal_field_names
        )
        self._journal = journal or InMemoryInteractionJournal()
        self._durable_tools = durable_tools
        self._deferred = deferred
        self._job_results = (JobResultTurns(self._journal, prompts, deferred.config.max_result_wakeups)
                             if deferred is not None else None)
        self._tool_access = tool_access
        self._runtime_checkpoint = runtime_checkpoint
        self._session_goals = session_goals
        self._model_invocations = ConversationModelInvocations(
            self._journal, model_originals if model_originals is not None else InMemoryModelInvocationOriginals(),
        )
        if budget is not None and (budget.journal is not self._journal
                                   or budget.bash_authorization != bash_authorization):
            raise ValueError("预算治理必须使用本对话的 Journal 和 Bash 授权")
        self._budget = budget or ConversationBudget(LoopBudgetPolicy(), self._journal, bash_authorization)
        self._context_hooks = context_hooks_factory(
            generate=lambda request, run_ref, history: self._generate_model(
                request, run_ref=run_ref, usage=self._journal.get(run_ref).usage, history=history),
            record_usage=self._record_model_usage,
        ) if context_hooks_factory is not None else ConversationContextHooks()
        self._tool_handlers = tool_handlers_factory(
            lambda call: self._effective_capabilities(run_ref=call.scope.turn_id, source_platform=call.source_platform),
            self._context_hooks.validate_history_resource,
        )
        self._decision_requests = DecisionRequestBuilder(
            journal=self._journal, budget=self._budget, tool_handlers=self._tool_handlers,
            answer_result=self._answer_result, prompts=self._prompts, context_hooks=self._context_hooks,
            model_invocations=self._model_invocations, tool_profile=self._tool_profile,
            durable_tools=self._durable_tools, deferred=self._deferred, job_results=self._job_results,
            session_goals=self._session_goals, runtime_checkpoint=self._runtime_checkpoint,
            goal_gate=self._goal_gate, task_turns=self._task_turns, can_ask=self.can_ask,
            loop_feedback_providers=lambda: self._loop_feedback_providers,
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
        input_artifact_refs: tuple[ResourceRef, ...] = (),
        on_registered: Callable[[str], None] | None = None,
        on_turn_stopping: Callable[[], None] | None = None,
    ) -> ConversationTurnView:
        return self._respond(
            session_id=session_id, principal=principal, source_platform=source_platform, message=message,
            turn_id=turn_id, client_request_id=client_request_id, create_session=create_session,
            input_source=(WebFollowupSource(client_request_id=client_request_id)
                          if source_platform == "web" and message is not None and client_request_id else None),
            input_artifact_refs=input_artifact_refs, on_registered=on_registered, on_turn_stopping=on_turn_stopping,
        )

    def run_delegated_turn(
        self, source: DelegatedTurnSource, *, source_platform: str, task: str,
        input_artifact_refs: tuple[ResourceRef, ...], deadline: datetime,
    ) -> ConversationTurnView:
        """Start or resume the one turn belonging to a leased local activation."""
        return self._respond(
            session_id=source.child_session_id, principal=source.parent.principal, source_platform=source_platform,
            input_source=source, client_request_id=source.activation_id, create_session=None,
            activation_deadline=deadline,
            message=ConversationMessage(role="user", content=task), input_artifact_refs=input_artifact_refs,
        )

    def _goal_gate(self, trace: InteractionTrace) -> Literal["active", "wrapup", "superseded"]:
        source = trace.goal_round
        if source is None:
            return "active"
        if self._session_goals is None or trace.source_platform != "web":
            return "superseded"
        if self._session_goals.round_is_current(trace.principal, trace.session_id, source):
            return "active"
        if self._session_goals.wrapup_allowed(trace.principal, trace.session_id, source, trace.turn_id):
            return "wrapup"
        return "superseded"

    def continue_session_goal(self, principal: AuthenticatedPrincipal, session_id: SessionId, *,
                              job_origin: ParentTaskBinding | None = None) -> bool:
        """Enter one new hosted turn only after its frozen predecessor has released the session."""
        if self._session_goals is None or session_id.startswith("child_"):
            raise PermissionError("此会话未装配 Goal 续轮")
        with self._journal.exclusive_session(principal=principal, session_id=session_id):
            tail = self._journal.last_turn(principal=principal, session_id=session_id)
            if tail is not None:
                if self._finish_interrupted_goal(tail):
                    return True
                if (tail.source_platform != "web" or tail.final_message is None
                        or tail.final_message.disposition not in {"answer", "limitation"}
                        or bool({"paused", "plan_review"} & tail.execution_restrictions)
                        or (tail.job_result is None and any(
                            work.kind != "job" for work in self._journal.active_work(parent_task(tail))))
                        or self._durable_tools.has_unsettled_commands(tail)
                        or any(op.receipt is None or op.receipt.status == "unknown" for op in tail.workspace_changes)):
                    return False
                self._validate_turn_input(tail, session_id, list(tail.messages), principal, "web", tail.input_artifact_refs)
            source = self._session_goals.next_round(principal, session_id,
                job_origin_turn=job_origin.turn_id if job_origin is not None else None)
            if source is None:
                return False
            job_source_id = self._session_goals.definition_turn(principal, session_id, source.goal_id)
            binding = (ParentTaskBinding(principal=principal, session_id=session_id, turn_id=job_source_id)
                       if job_source_id is not None and self._deferred is not None else None)
            if job_origin is not None and job_origin != binding:
                return False
            instruction = self._prompts.render("conversation.goal.round", goal=source.model_dump_json())
            if binding is not None and self._journal.has_pending_job_work(binding):
                instruction += "\n" + self._prompts.render("conversation.goal.job_results")
            input_source = tail
            if tail is not None and tail.job_result is not None:
                input_source = next((item for item in reversed(self._journal.session_runs(
                    principal=principal, session_id=session_id,
                )) if item.job_result is None), None)
            self._respond(session_id=session_id, principal=principal, source_platform="web",
                message=ConversationMessage(role="system", content=instruction), goal_round=source, goal_job_origin=binding,
                input_artifact_refs=input_source.input_artifact_refs if input_source is not None else (),
                create_session=tail is None)
            return True

    def advance_deferred(self, binding: ParentTaskBinding) -> ConversationTurnView | None:
        with self._journal.exclusive_session(principal=binding.principal, session_id=binding.session_id):
            origin = self._journal.get(binding.turn_id)
            if origin is None or parent_task(origin) != binding:
                return None
            arguments = dict(session_id=origin.session_id, principal=origin.principal,
                             source_platform=origin.source_platform)
            if origin.final_message is None:
                limits = self._journal.budget_limits(binding)
                if (limits is not None and datetime.now(UTC) >= limits.deadline_at
                        and self._journal.active_work(binding)):
                    return None
                return self.respond(**arguments, turn_id=origin.turn_id)
            if self._job_results is None:
                return None
            tail = self._journal.last_turn(principal=origin.principal, session_id=origin.session_id)
            if tail is None:
                return None
            if tail.job_result is not None and tail.job_result.origin == binding and tail.final_message is None:
                return self.respond(**arguments, turn_id=tail.turn_id)
            if (tail.final_message is None or self._durable_tools.has_unsettled_commands(tail)
                    or any(item.receipt is None or item.receipt.status == "unknown" for item in tail.workspace_changes)):
                return None
            view = self._recorded_turn_view(tail, self._turn_todo(tail), validate_delivery=False)
            if view is None or view.pending_interaction is not None:
                return None
            self._validate_turn_input(origin, origin.session_id, list(origin.messages), origin.principal,
                                      origin.source_platform, origin.input_artifact_refs)
            result = self._job_results.prepare(
                origin, tail, view.message, remaining_model_tokens=self._budget.remaining_model_tokens(origin, origin.usage),
            )
            if result is None or not self._journal.assign_job_result(result):
                return None
            return self.respond(**arguments, turn_id=result.turn_id)

    def can_ask(self, trace: InteractionTrace) -> bool:
        return plan_review_available(trace) and self.question_channel_open(trace.principal, trace.source_platform)

    def question_channel_open(self, principal: AuthenticatedPrincipal, platform: str) -> bool:
        return not self._answer_result.config.test_mode and self._interaction_channel_available(principal, platform)

    def answer_question(self, *, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: str,
                        request_id: str, answer: str) -> ClarificationReply:
        scope = ExecutionScope(principal=principal, session_id=session_id, turn_id=turn_id)
        reply = ClarificationReply(request_id=request_id, answer=answer)
        return self._journal.answer_question(scope, reply, can_ask=self.can_ask)

    def refresh_waiting_interaction(self, trace: InteractionTrace) -> InteractionTrace:
        if trace.awaiting_approval:
            return self._journal.refresh_approval(trace, available=self._approval_channel_open)
        if trace.pending_question is not None:
            return self._journal.refresh_question(trace, can_ask=self.can_ask)
        return trace

    def recover_web_turn(self, trace: InteractionTrace, *,
                         on_turn_stopping: Callable[[], None] | None = None) -> ConversationTurnView | None:
        refreshed = self.refresh_waiting_interaction(trace)
        if refreshed.revision != trace.revision and refreshed.final_message is not None:
            return self._recorded_turn_view(refreshed, self._turn_todo(refreshed))
        trace = refreshed
        if (trace.source_platform != "web" or trace.final_message is not None
                or self._durable_tools.has_unsettled_commands(trace)
                or self._recorded_turn_view(trace, self._turn_todo(trace)) is not None):
            return None
        return self.respond(principal=trace.principal, session_id=trace.session_id, turn_id=trace.turn_id,
                            on_turn_stopping=on_turn_stopping)

    def settle_host_failure(self, turn_id: str, failure: ConversationFailure) -> bool:
        trace = self._journal.get(turn_id)
        if (trace is None or trace.final_message is not None
                or failure.failure_stage == "application_persistence" or self._durable_tools.has_unsettled_commands(trace)
                or any(item.receipt is None or item.receipt.status == "unknown" for item in trace.workspace_changes)
                or trace.has_unsettled_mcp_writes):
            return False
        self._journal.put(trace.with_failure(failure.public_detail), expected_revision=trace.revision)
        return True

    def stop_web_turn(self, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: str) -> ConversationTurnView:
        trace = self._journal.stop_waiting_turn(ExecutionScope(
            principal=principal, session_id=session_id, turn_id=turn_id))
        return self._recorded_turn_view(trace, self._turn_todo(trace), validate_delivery=False)

    def _finish_interrupted_goal(self, tail: InteractionTrace) -> bool:
        if (tail.goal_round is None or tail.source_platform != "web" or tail.final_message is not None
                or self._goal_gate(tail) == "active" or self._journal.active_work(parent_task(tail))
                or self._recorded_turn_view(tail, self._turn_todo(tail)) is not None):
            return False
        self.respond(session_id=tail.session_id, principal=tail.principal, source_platform="web", turn_id=tail.turn_id)
        return True

    def _respond(
        self, *, session_id: SessionId, principal: AuthenticatedPrincipal, source_platform: str,
        message: ConversationMessage | None = None, turn_id: str | None = None,
        client_request_id: str | None = None, create_session: bool | None = False,
        input_artifact_refs: tuple[ResourceRef, ...] = (), on_registered: Callable[[str], None] | None = None,
        on_turn_stopping: Callable[[], None] | None = None, goal_round: GoalRoundSource | None = None,
        goal_job_origin: ParentTaskBinding | None = None,
        input_source: TurnInputSource | None = None,
        activation_deadline: datetime | None = None,
    ) -> ConversationTurnView:
        if not session_id:
            raise ConversationInputError("session_id must not be empty")
        if goal_round is not None:
            identity = json.dumps([principal.principal_id, session_id, goal_round.goal_id, goal_round.round_number])
            run_ref = f"turn_goal_{sha256(identity.encode()).hexdigest()[:24]}"
        elif message is not None:
            if message.role != "user" or not client_request_id or turn_id is not None:
                raise ConversationInputError("提交新轮次需要一条用户消息和请求标识")
            delegated = isinstance(input_source, DelegatedTurnSource)
            if create_session is None and source_platform != "feishu" and not delegated:
                raise ConversationInputError("此入口需明确创建或续接会话")
            run_ref = submitted_turn_id(principal, session_id, client_request_id)
            prior = self._journal.get(run_ref)
            if prior is not None and not delegated:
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
                if prior is not None and isinstance(input_source, DelegatedTurnSource):
                    if (prior.input_source != input_source or prior.messages[-1] != message
                            or prior.input_artifact_refs != input_artifact_refs):
                        raise ConversationOperationConflict("激活与既有子轮次的输入不一致")
                    messages = list(prior.messages)
                elif message is None:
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
                        goal_round=prior.goal_round if prior is not None else goal_round,
                        goal_job_origin=prior.goal_job_origin if prior is not None else goal_job_origin,
                        input_source=input_source,
                        activation_deadline=activation_deadline,
                        requested_session_creation=create_session if message is not None and message.role == "user" else None,
                    )
                except ConversationOperationConflict:
                    trace = self._journal.get(run_ref)
                    if trace is not None and trace.failure is not None and trace.failure.reason_code == "turn_stopped":
                        return self._recorded_turn_view(trace, self._turn_todo(trace))
                    raise
                except ConversationFailure as error:
                    trace = self._journal.get(run_ref)
                    if trace is not None and trace.failure is not None and trace.failure.reason_code == "turn_stopped":
                        return self._recorded_turn_view(trace, self._turn_todo(trace))
                    if error.failure_stage == "model_selection" and self.settle_host_failure(run_ref, error):
                        settled = self._journal.get(run_ref)
                        return self._recorded_turn_view(settled, settled.todo)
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
                                    todo=trace.todo,
                                    message=str(error),
                                )
                    self.settle_host_failure(run_ref, error)
                    raise
                return turn
        except ConversationWriterBusy as exc:
            if message is None or isinstance(input_source, DelegatedTurnSource):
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
        tail = self.refresh_waiting_interaction(tail)
        view = self._recorded_turn_view(tail, self._turn_todo(tail))
        unresolved_workspace = any(
            item.receipt is None or item.receipt.status == "unknown" for item in tail.workspace_changes
        )
        if (view is None or view.disposition in {"confirmation_required", "waiting_results", "plan_ready", "question_required"}
                or view.pending_interaction is not None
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
        view = self._recorded_turn_view(prior, self._turn_todo(prior))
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
            require_bash_authorization(prior, self._bash_authorization, self._journal)
        if (prior.answer_protocol_version != AnswerProtocolVersion.MARKDOWN_STATUS
                or prior.answer_result_binding != self._answer_result.config):
            raise ConversationOperationConflict("原运行的回答模块绑定缺失或与本次装配不同，请使用新对话进行独立运行。")
        if prior.tool_profile_binding != self._tool_profile:
            raise ConversationOperationConflict("原轮次的 Conversation 工具组与当前配置不同，请使用原配置恢复。")
        self._require_skill_scope(prior, self._skill_scope_digest(principal, session_id, source_platform))
        if (prior.workspace_changes or prior.mcp_approvals) and source_platform != "web":
            raise PermissionError("工作区对话只能通过 Web 恢复")

    def _skill_scope_digest(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, source_platform: str,
    ) -> str | None:
        return (self._skill_tools.scope_digest(principal, session_id, source_platform=source_platform)
                if self._skill_tools is not None else None)

    def _require_skill_scope(self, trace: InteractionTrace, current_digest: str | None) -> None:
        if trace.skill_scope_digest != current_digest:
            raise ConversationOperationConflict(self._prompts.render("skills.scope_changed"))

    def _turn_todo(self, trace: InteractionTrace) -> TodoSnapshot | None:
        return todo_for_turn(trace, self._journal)

    def _recorded_turn_view(
        self, prior: InteractionTrace, todo: TodoSnapshot | None,
        *, validate_delivery: bool = True,
    ) -> ConversationTurnView | None:
        session_id, run_ref = prior.session_id, prior.turn_id
        if (request := pending_interaction(prior)) is not None:
            return self._interaction_view(prior, request, todo)
        if prior.workspace_changes and prior.final_message is None:
            receipt = prior.workspace_changes[-1].receipt
            if receipt is not None and receipt.status != "applied":
                message = WORKSPACE_RECEIPT_TEXT[receipt.status]
                return ConversationTurnView(
                    session_id=session_id, turn_id=run_ref, disposition="limitation",
                    message=ConversationMessage(role="assistant", content=message), todo=todo,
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
                todo=todo, plan_mode=prior.plan_mode,
                failure=prior.failure,
            )
        if self._deferred is not None and prior.job_result is None:
            parent = parent_task(prior)
            if self._journal.deferred_closed(parent):
                return ConversationTurnView(turn_id=run_ref, session_id=session_id, disposition="limitation",
                    message=ConversationMessage(role="assistant", content=DEFERRED_CLOSED_TEXT),
                    resources=self._deferred_delivery_resources(prior), todo=todo)
            if (wait := self._journal.waiting_for(parent)) is not None:
                return ConversationTurnView(turn_id=run_ref, session_id=session_id, disposition="waiting_results",
                    message=ConversationMessage(role="assistant", content=wait.progress or WAITING_TEXT),
                    todo=todo)
        return None

    def _deferred_delivery_resources(self, trace: InteractionTrace) -> tuple[ArtifactResourceItem, ...]:
        if self._artifact_port is None or self._deferred is None:
            return ()
        parent = result_owner(trace)
        owners = (parent, trace.goal_job_origin) if trace.goal_job_origin is not None else (parent,)
        notices = tuple(notice for owner in owners
                        for notice in self._journal.reportable_deliveries(owner, consumer=trace.turn_id))
        explicit = tuple(item.job_output_notice for item in trace.inputs
                         if isinstance(item, ActionObservation) and item.job_output_notice is not None)
        return delivery_resource_items(trace.principal, (*notices, *explicit),
            partial(self._artifact_port.resource_item, principal=trace.principal, owner=trace.principal))

    def add_decision_preparer(self, preparer: DecisionPreparer) -> None:
        self._decision_preparers = (*self._decision_preparers, preparer)

    def add_loop_feedback_provider(self, provider: LoopFeedbackProvider) -> None:
        self._loop_feedback_providers = (*self._loop_feedback_providers, provider)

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
        goal_round: GoalRoundSource | None = None,
        goal_job_origin: ParentTaskBinding | None = None,
        requested_session_creation: bool | None = None,
        input_source: TurnInputSource | None = None,
        activation_deadline: datetime | None = None,
    ) -> ConversationTurnView:
        prior = self._journal.get(turn_id)
        result_turn = prior is not None and prior.job_result is not None
        if not messages or messages[-1].role != ("system" if goal_round is not None or result_turn else "user"):
            raise ConversationInputError("轮次输入与来源不符")
        if self._model_client is None and self._session_model_catalog is None:
            raise ConversationFailure(
                "conversation model is not configured",
                reason_code="model_not_configured",
                failure_stage="application_configuration",
            )
        owner = principal
        run_ref = turn_id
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
            bash_parent = None
            if isinstance(input_source, DelegatedTurnSource):
                bash_parent = delegated_bash_parent(input_source, authorization, self._journal)
                analysis_bound = bash_parent is not None
                bound = False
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
            run_deadline = activation_deadline
            if bash_parent is not None:
                if activation_deadline is None:
                    raise PermissionError("子轮次 Bash 缺少原激活截止时间")
                run_deadline = min(bash_parent.run_deadline_at, activation_deadline)
            elif analysis_bound:
                run_deadline = now + timedelta(seconds=authorization.turn_timeout_seconds)
            elif bound:
                run_deadline = now + timedelta(seconds=deployment.limits.run_timeout_seconds)
            inherited_read_only = False
            direct_goal_command = None
            if goal_round is not None:
                origin_id = self._session_goals.creation_turn(principal, session_id, goal_round.goal_id)
                origin = self._journal.get(origin_id) if origin_id is not None else None
                inherited_read_only = any(
                    source is not None and source.job_result is None and "read_only" in source.execution_restrictions
                    for source in (origin, tail)
                )
                if tail is None and goal_round.round_number == 1:
                    direct_goal_command = self._session_goals.creation_command(principal, session_id, goal_round.goal_id)
                    if direct_goal_command is None:
                        raise ConversationOperationConflict("空会话的首个 Goal 轮次缺少用户创建命令")
            prior = InteractionTrace(
                timing=TurnTiming.start(),
                goal_round=goal_round,
                goal_job_origin=goal_job_origin,
                direct_goal_command=direct_goal_command,
                requested_session_creation=requested_session_creation,
                input_source=input_source,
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
                run_deadline_at=run_deadline,
                max_execution_seconds=(authorization.max_execution_seconds if analysis_bound
                                       else deployment.limits.max_execution_seconds if bound else None),
            )
            self._journal.put(prior)
            if on_registered is not None:
                on_registered(run_ref)
        self._validate_turn_input(prior, session_id, messages, principal, source_platform, input_artifact_refs)
        prior = self.refresh_waiting_interaction(prior)
        prior = self._recover_model_costs(prior)
        for operation in prior.workspace_changes:
            if operation.decision is not None and operation.receipt is None:
                if self._workspace_changes is None:
                    settle_unavailable_workspace(self._journal, operation)
                else:
                    self._workspace_changes.execute_decision(operation, permitted=(
                        self._approval_channel_open(prior) and not prior.execution_restrictions
                        and not self._budget.action_dispatch_exhausted(prior)))
                prior = self._journal.get(run_ref)
        if self._deferred is not None and prior.final_message is None and prior.job_result is None:
            self._journal.resume_deferred(ExecutionScope(principal=principal, session_id=session_id, turn_id=run_ref),
                parent_task(prior), steering=bool(self._journal.pending_steering(run_ref)))
            prior = self._journal.get(run_ref)
        todo = self._turn_todo(prior)
        existing_view = self._recorded_turn_view(prior, todo)
        if existing_view is not None:
            return existing_view
        plan = prior.pending_model_retry
        if plan is not None and datetime.now(UTC) < plan.retry_at and not deadline_elapsed(prior.run_deadline_at):
            raise ConversationModelRetryWaiting(plan, run_ref, session_id)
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
                    todo=todo, message=message)
            scope = ExecutionScope(principal=principal, turn_id=run_ref, session_id=session_id)
            trace = self._model_journal_call("agent_interaction_turn", self._model_invocations.recover_model_response_originals, scope)
            if not any(record.step_no is not None and not record.consumed for record in trace.model_decisions):
                exhausted = deadline_elapsed(trace.run_deadline_at) or self._budget.new_decision_exhausted(trace, trace.usage)
                if self._journal.pending_steering(run_ref) and exhausted:
                    return self._budget_exhausted(session_id, run_ref, principal, messages, inputs, trace.usage,
                        execution_order, concurrent_batches, context_composition, todo)
                if not exhausted and self._pending_final_candidate(inputs, trace) is None:
                    for prepare in self._decision_preparers:
                        prepare(trace)
                claimed = self._journal.claim_steering(scope)
                if claimed.steering != trace.steering:
                    for prepare in self._decision_preparers:
                        prepare(claimed)
                trace = claimed
            usage = trace.usage
            decision = self._pending_final_candidate(inputs, trace)
            model_response = None
            protocol_feedback = None
            rejected_intervals: list[ToolCallInterval] = []
            decision_trace = self._journal.get(run_ref)
            paid_main = any(not record.consumed and record.active_response_refs
                and record.operation == "agent_interaction_turn" for record in decision_trace.model_decisions)
            if decision is None and not paid_main and decision_trace.pending_main_decision is None:
                if deadline_elapsed(trace.run_deadline_at):
                    return self._fail_closed_limitation(
                        session_id, run_ref, principal, messages, inputs, usage, execution_order,
                        concurrent_batches, context_composition,
                        todo=todo, message=self._prompts.render('conversation.service.run_deadline_limitation'),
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
                                    todo,
                    )
            capabilities = self._effective_capabilities(run_ref=run_ref, source_platform=source_platform)
            if decision is None:
                result = self._decide(
                    rejected_intervals=rejected_intervals,
                    run_ref=run_ref, messages=messages, source_platform=source_platform,
                    capabilities=capabilities,
                    inputs=inputs, usage=usage, turn_index=usage.model_turns, todo=todo)
                if isinstance(result, ConversationTurnView):
                    return result
                decision, model_response, composition, protocol_feedback = result
                inputs = list(self._journal.get(run_ref).inputs)
                usage = self._record_model_usage(self._journal.get(run_ref).usage, model_response, model_turn=True, run_ref=run_ref)
                if not any(item.turn_index == composition.turn_index for item in context_composition):
                    context_composition.append(composition)
                self._commit(run_ref, principal, messages, inputs, usage, execution_order,
                    concurrent_batches, context_composition,
                    todo=todo, model_response=model_response, consume_step=False)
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
                    todo=todo,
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
                    parent = result_owner(trace)
                    pending = self._journal.pending_deliveries(parent, consumer=trace.turn_id)
                    unfinished = (() if trace.job_result is not None else self._journal.active_work(parent))
                    if pending or any(work.kind != "job" or not can_finish_with_jobs(trace) for work in unfinished):
                        inputs.append(DecisionFeedback(action_id="deferred_results", reason_code="deferred_results_pending",
                            message="后台结果尚未完成交付。请读取已有结果，或用 await_results 等待已受理的工作并告知阶段进展。"))
                        self._commit(run_ref, principal, messages, inputs, usage, execution_order,
                                     concurrent_batches, context_composition, todo=todo)
                        continue
                if (trace.plan_mode is not None and trace.plan_mode.active
                        and plan_review_available(trace) and not self._answer_result.config.test_mode
                        and decision.disposition == "answer"):
                    inputs.append(required_plan_review_feedback(self._prompts))
                    self._commit(
                        run_ref,
                        principal,
                        messages,
                        inputs,
                        usage,
                        execution_order,
                        concurrent_batches,
                        context_composition,
                        todo=todo,
                    )
                    continue
                if (trace.plan_mode is not None and trace.plan_mode.active and decision.disposition == "answer"
                        and (not plan_review_available(trace) or self._answer_result.config.test_mode)):
                    decision = FinalMessage(disposition="limitation", segments=(*decision.segments,
                        ConversationAnswerSegment(text=self._prompts.get("conversation.plan_mode.channel_required").template)))
                if self._pending_final_candidate(inputs, trace) != decision:
                    inputs.append(self._answer_submission(decision, run_ref=run_ref, principal=principal, turn=step_no))
                    self._commit(run_ref, principal, messages, inputs, usage, execution_order,
                                 concurrent_batches, context_composition, todo=todo)
                if prior.deployment_digest is not None and decision.disposition == "answer":
                    if self._experiment_completion is None:
                        raise ConversationFailure(self._prompts.render('conversation.service.experiment_delivery_check_unavailable'))
                    try:
                        self._experiment_completion.validate(self._journal.get(run_ref))
                    except DeliveryIncomplete as error:
                        inputs.append(self._experiment_completion_feedback(error))
                        self._commit(run_ref, principal, messages, inputs, usage, execution_order,
                                     concurrent_batches, context_composition, todo=todo)
                        continue
                if (
                    decision.disposition == "answer"
                    and on_turn_stopping is not None
                    and not self._journal.pending_steering(run_ref)
                ):
                    on_turn_stopping()
                try:
                    self._commit(run_ref, principal, messages, inputs, usage, execution_order,
                                 concurrent_batches, context_composition, final_message=decision,
                                 todo=todo)
                except ConversationDeferredPending:
                    self._commit(run_ref, principal, messages, inputs, usage, execution_order,
                                 concurrent_batches, context_composition, todo=todo)
                    continue
                return ConversationTurnView(
                    turn_id=run_ref,
                    session_id=session_id,
                    disposition=decision.disposition,
                    resources=self._deferred_delivery_resources(self._journal.get(run_ref)),
                    message=ConversationMessage(
                        role="assistant", content=decision.message
                    ),
                    todo=todo, plan_mode=self._journal.get(run_ref).plan_mode,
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
            pending_intervals = {interval.call_id: interval for interval in record.tool_intervals
                                 if interval.settled_at is None and interval.call_id not in settled_ids}
            sent = {item.action_id: item for item in trace.mcp_write_dispatches if item.origin == origin}
            interrupted = {call_id: interval for call_id, interval in pending_intervals.items()
                           if interval.dispatch_protection == "may_have_dispatched" or call_id in sent}
            pending_rejections = {
                item.action_id: item.before_dispatch() for item in decision.calls
                if isinstance(item, DecisionFeedback) and item.action_id not in settled_ids
            }
            if pending_rejections:
                inputs.extend(pending_rejections.values())
                self._commit(run_ref, principal, messages, inputs, usage, execution_order, concurrent_batches,
                             context_composition, todo=todo, consume_step=False,
                             tool_intervals=ToolCallInterval.settle_batch(
                                 pending_rejections, datetime.now(UTC), pending=pending_intervals))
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
                            execution_request_digest=sent[action.action_id].request_digest if action.action_id in sent else None,
                            payload={"ok": False, "error_kind": "unknown",
                                     "error": self._prompts.get("conversation.dispatch.unsettled").template,
                                     "dispatch_settled": False},
                        ))
                        execution_order.append(action.action_id)
                        intervals.append(marker.settle(datetime.now(UTC)))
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
                            message=self._prompts.get("conversation.dispatch.unsettled").template).before_dispatch())
                    intervals.extend(ToolCallInterval.settle_batch((x.action_id for x in runnable), rejected_at,
                                                                 pending=pending_intervals))
                    runnable.clear()

                if runnable and latest.bash_authorization_digest is not None:
                    self._admit_research_model_call(run_ref, usage)
                    latest = self._journal.get(run_ref)
                if runnable and self._budget.action_dispatch_exhausted(latest):
                    budget_message = self._prompts.get("conversation.service.execution_budget_limitation").template
                    if not ordered_review:
                        return self._budget_exhausted(
                            session_id, run_ref, principal, messages, inputs, usage, execution_order,
                            concurrent_batches, context_composition, todo,
                            actions=tuple(runnable), rejected_intervals=(*intervals, *ToolCallInterval.settle_batch(
                                (x.action_id for x in runnable), datetime.now(UTC), pending=pending_intervals)),
                        )
                    for action in runnable:
                        inputs.append(DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                            reason_code="budget_exhausted", message=budget_message, disposition="fail_closed").before_dispatch())
                    intervals.extend(ToolCallInterval.settle_batch((x.action_id for x in runnable), datetime.now(UTC),
                                                                 pending=pending_intervals))
                    runnable.clear()

                confirmations = () if self._budget.tool_calls_exhausted(usage, trace) else tuple(
                    (action, handler.prepare_approval) for action in runnable
                    if (handler := self._tool_handlers.resolve(action.handler_key)) is not None
                    and handler.prepare_approval is not None
                )
                for action, prepare_approval in confirmations:
                    started = datetime.now(UTC)
                    feedback = self._dispatch_boundary(latest, action)
                    if feedback is None:
                        try:
                            if not self._approval_channel_open(latest):
                                raise PermissionError("当前任务没有可用的审批应答入口。")
                            request = prepare_approval(
                                self._tool_step_call(action, latest, source_platform, origin), latest,
                                len(decision.calls), action.action_id in committed_call_ids,
                                active_todo_item(todo),
                            )
                        except (ValueError, PermissionError, ConversationOperationConflict) as error:
                            feedback = self._name_action_feedback(self._application_operation_feedback(action, error), runnable)
                        else:
                            return self._interaction_view(latest, request, todo)
                    denied = (action,) if ordered_review else tuple(runnable)
                    inputs.append(feedback.before_dispatch(
                        batch=None if ordered_review else tuple(item.action_id for item in denied)))
                    intervals.extend(ToolCallInterval.settle_batch((item.action_id for item in denied), started,
                                                                 pending=pending_intervals))
                    runnable = [item for item in runnable if item not in denied]
                    if not ordered_review:
                        break

                observed_ids = {item.action_id for item in inputs[record.input_start:]
                                if isinstance(item, ActionObservation)}
                def persist_result(result: _ActionResult, interval: ToolCallInterval) -> None:
                    nonlocal usage
                    response = result.interaction_input
                    inputs.append(response)
                    if isinstance(response, ActionObservation):
                        execution_order.append(result.action_id)
                    started_agent = (isinstance(response, ActionObservation) and response.status == "succeeded"
                                     and isinstance(data := response.payload.get("data"), dict) and "activation_ref" in data)
                    usage = usage.model_copy(update={"tool_calls": usage.tool_calls + 1,
                                                     "agent_calls": usage.agent_calls + int(started_agent)})
                    concurrent_batches[:] = self._journal.get(run_ref).concurrent_batches
                    self._commit(run_ref, principal, messages, inputs, usage, execution_order,
                                 concurrent_batches, context_composition, todo=todo,
                                 consume_step=False, tool_intervals=(interval,))

                rejected, pending_approval = self._execute_actions(
                    tuple(runnable), session_id=session_id, run_ref=run_ref, principal=principal,
                    owner=owner, source_platform=source_platform, origin=origin, usage=usage,
                    committed_action_ids=committed_call_ids,
                    committed_inputs=self._task_inputs(self._task_turns(run_ref), inputs),
                    todo_item=active_todo_item(todo), track_dispatch=ordered_review,
                    duplicate_await=duplicate_await, pending_intervals=pending_intervals, persist_result=persist_result,
                    earlier_requests=tuple(action for action in (*preceding, *actions) if action.action_id in observed_ids),
                )
                inputs.extend(item.interaction_input for item in rejected)
                wait = (self._deferred.wait_from(inputs[record.input_start:], now=datetime.now(UTC))
                        if self._deferred is not None and complete and pending_approval is None else None)
                self._commit(
                    run_ref, principal, messages, inputs, usage, execution_order, concurrent_batches,
                    context_composition, todo=todo, deferred_wait=wait, mcp_approval=pending_approval,
                    consume_step=complete and pending_approval is None,
                    tool_intervals=(*intervals, *(item.interval for item in rejected if item.interval is not None)),
                )
                if pending_approval is not None:
                    return self._interaction_view(latest, pending_approval.public_request, todo)
                if complete:
                    return self._recorded_turn_view(self._journal.get(run_ref), todo)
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
                        control, latest, todo, record.prepared_composition.todo_ref if record.prepared_composition else None,
                        step_no=record.step_no, committed_call_ids=committed_call_ids, has_business_calls=bool(decision.actions),
                    )
                    if effect.feedback is not None:
                        inputs.append(effect.feedback.before_dispatch(batch=None if ordered_review else (
                            control.call_id, *(item.action_id for item in remaining))))
                    if effect.todo is not None:
                        todo = effect.todo
                    if effect.question is not None or (effect.feedback is not None and not ordered_review):
                        self._commit(
                            run_ref, principal, messages, inputs, usage, execution_order, concurrent_batches,
                            context_composition, todo=todo, plan_mode=effect.plan_mode, question=effect.question,
                            call_dispositions=(effect.disposition,) if effect.disposition is not None else (),
                            tool_intervals=ToolCallInterval.settle_batch(
                                (action.action_id for action in remaining), datetime.now(UTC), pending=pending_intervals),
                        )
                        if effect.question is not None:
                            return self._recorded_turn_view(self._journal.get(run_ref), todo)
                        continue
                    self._commit(
                        run_ref, principal, messages, inputs, usage, execution_order, concurrent_batches,
                        context_composition, todo=todo, plan_mode=effect.plan_mode, consume_step=False,
                        call_dispositions=(effect.disposition,) if effect.disposition is not None else (),
                    )
            if (view := settle_segment(remaining, complete=True, preceding=preceding)) is not None:
                return view
            inputs = list(self._journal.get(run_ref).inputs)

    def _settle_control_tool(
        self, call: ControlToolCall, trace: InteractionTrace, todo: TodoSnapshot | None,
        bound_todo: TodoVersionRef | None, *, step_no: int, committed_call_ids: frozenset[str], has_business_calls: bool,
    ) -> ControlToolResult:
        if call.call_id in committed_call_ids:
            return ControlToolResult(feedback=self._duplicate_call_feedback(call.call_id, action_name=call.name))
        handler = self._tool_handlers.resolve_control(call.handler_key)
        if call.name == CLARIFICATION_TOOL and not self.can_ask(trace):
            return ControlToolResult(feedback=DecisionFeedback(action_id=call.call_id, action_name=call.name,
                reason_code="question_channel_unavailable", message="当前渠道无法接收该问题的答复。"))
        if handler is None:
            return ControlToolResult(feedback=DecisionFeedback(
                action_id=call.call_id, action_name=call.name, reason_code="capability_missing",
                message="原步骤声明的会话控制能力已不可用。", disposition="fail_closed",
            ))
        if not handler.available(trace):
            return ControlToolResult(feedback=DecisionFeedback(action_id=call.call_id, action_name=call.name,
                reason_code="execution_restricted", message=self._prompts.render(
                    "conversation.execution_restriction.active", mode=", ".join(sorted(trace.execution_restrictions)))))
        effect = handler.settle(call, ControlToolContext(
            trace=trace, todo=todo, bound_todo=bound_todo, step_no=step_no, has_business_calls=has_business_calls,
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
                usage = usage.model_copy(update={"tool_calls": usage.tool_calls + 1})
            self._append_artifact_sources(run_ref, inputs)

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

            self._journal.update(
                accepted.execution_scope,
                settle_recovered,
            )
        self._append_artifact_sources(run_ref, inputs)
        return inputs, usage, execution_order

    def list_sessions(self, *, principal: AuthenticatedPrincipal) -> tuple[ConversationSessionSummary, ...]:
        return self._journal.list_sessions(principal=principal)

    def turn_view(self, turn_id: str, *, principal: AuthenticatedPrincipal) -> ConversationTurnView | None:
        trace = self.trace(turn_id, principal=principal)
        if trace is None:
            raise ConversationOperationNotFound("轮次不存在")
        return self._recorded_turn_view(trace, self._turn_todo(trace))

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

    def _interaction_view(self, trace: InteractionTrace, request: PendingInteraction,
                          todo: TodoSnapshot | None) -> ConversationTurnView:
        return ConversationTurnView(session_id=trace.session_id, turn_id=trace.turn_id,
            disposition=request.disposition, pending_interaction=request, todo=todo, plan_mode=trace.plan_mode,
            message=ConversationMessage(role="assistant", content=request.notice(self._prompts)))

    def approval_channel_available(self, principal: AuthenticatedPrincipal, source_platform: str, *,
                                   workspace_session: SessionId | None = None) -> bool:
        if workspace_session is not None:
            owner = self._workspace_changes
            if owner is None or (principal, workspace_session) != (owner.binding.principal, owner.binding.session_id):
                return False
        return source_platform == "web" and self.question_channel_open(principal, source_platform)

    def _approval_channel_open(self, trace: InteractionTrace) -> bool:
        return plan_review_available(trace) and self.approval_channel_available(
            trace.principal, trace.source_platform,
            workspace_session=trace.session_id if trace.pending_workspace_approval is not None else None)

    def decide_approval(self, *, session_id: SessionId, turn_id: str, principal: AuthenticatedPrincipal,
                        request_id: str, command_digest: str, decision: ApprovalDecision) -> ApprovalDecisionReceipt:
        reply = ApprovalDecisionReceipt(request_id=request_id, command_digest=command_digest, decision=decision)
        scope = ExecutionScope(principal=principal, session_id=session_id, turn_id=turn_id)

        return self._journal.decide_approval(scope, reply, available=self._approval_channel_open)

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
        try:
            return self._decide_initial_or_resume(run_ref=run_ref, source_platform=source_platform,
                rejected_intervals=rejected_intervals, **arguments)
        except ConversationFailure as failure:
            if failure.reason_code != "provider_context_overflow" or failure.operation != "agent_interaction_turn":
                raise
            retry = self._prepare_overflow_replacement(run_ref, source_platform, arguments)
            if retry is None:
                raise
        original, projected, prepared = retry
        return self._decide_once(projected.request, projected.composition, history=projected.history,
            run_ref=run_ref, usage=arguments["usage"], rejected_intervals=rejected_intervals,
            prepared=prepared, replaces=original)

    def _prepare_overflow_replacement(self, run_ref, source_platform, arguments):
        trace = self._journal.get(run_ref)
        original = trace.pending_main_decision
        recover = self._context_hooks.recover_overflow
        if (original is None or original.replaces_invocation_id is not None or original.active_response_refs
                or original.history is None or recover is None or not original.attempts):
            return None
        failure = original.terminal_provider_failure
        capacity = next((attempt.capacity for attempt in original.attempts
                         if failure is not None and attempt.attempt_id == failure.attempt_id), None)
        if capacity is None:
            return None
        catalog = self._session_model_catalog
        binding = original.step_binding
        prepared = None
        if catalog is not None and binding is not None and binding.selection is not None:
            try:
                prepared = catalog.prepare(binding.selection, principal=trace.principal,
                                           expected_transport_id=binding.transport_id)
            except ModelSelectionUnavailable as error:
                raise self._model_selection_failure(error) from error
        client = prepared if prepared is not None else self._model_client
        frozen = self._model_journal_call(original.operation, self._model_invocations.model_request, run_ref, original).restore(BaseModel)

        def build(*, history_reader=None, refresh_inputs=False):
            current = self._journal.get(run_ref)
            source = {**arguments, "inputs": current.inputs[:original.input_start], "usage": current.usage,
                "capabilities": self._effective_capabilities(run_ref=run_ref, source_platform=source_platform)}
            request, composition, sources, history, prunes = self._decision_requests.build_decision_request(
                run_ref=run_ref, **source, history_reader=history_reader)
            if request.action_definitions != frozen.action_definitions:
                raise ConversationOperationConflict("窗口恢复无法保留本步骤绑定的工具")
            request = replace(frozen, messages=request.messages, model_history=request.model_history,
                context_projection_ref=request.context_projection_ref)
            return LoopDecisionProjection(request, composition, sources, history, prunes)

        try:
            projected = recover(run_ref, build, client.measure_capacity, capacity.estimated_input_tokens,
                                original.history.activation_digest)
        except (OSError, ValueError, ModelCapacityRefused, ConversationOperationConflict, ConversationFailure) as error:
            if isinstance(error, ConversationFailure) and error.failure_stage == "application_persistence":
                raise
            log_event(_LOGGER, logging.WARNING, "conversation.context_recovery_unsuccessful",
                      turn_id=run_ref, invocation_id=original.invocation_id, error_type=type(error).__name__)
            return None
        return (original, projected, prepared) if projected is not None else None

    def _decide_initial_or_resume(self, *, run_ref: str, source_platform: str,
                                  rejected_intervals: list[ToolCallInterval], **arguments):
        trace = self._journal.get(run_ref)
        pending = trace.pending_main_decision
        if pending is not None:
            if pending.terminal_provider_failure is not None:
                failure = ModelInvocationUnavailable(pending.operation, pending.terminal_provider_failure,
                    provider_response_complete=bool(pending.active_response_refs), stop_reason=pending.retry_stop_reason)
                raise self._model_failure(failure, message="", failure_stage="provider_request",
                                          component="conversation_interaction_loop")
            if pending.history is None or pending.prepared_composition is None:
                raise ConversationOperationConflict("已登记主模型调用缺少冻结上下文")
            original = self._model_journal_call(pending.operation, self._model_invocations.model_request, run_ref, pending)
            return self._decide_once(original.restore(BaseModel), pending.prepared_composition, history=pending.history,
                run_ref=run_ref, usage=arguments["usage"], rejected_intervals=rejected_intervals)
        catalog = self._session_model_catalog
        prepared = None
        try:
            if trace.preparing_model_step is None:
                previous_plan_mode = trace.plan_mode
                scope = ExecutionScope(principal=trace.principal, session_id=trace.session_id, turn_id=run_ref)
                default = catalog.default_selection(trace.principal) if catalog is not None else None
                identify = partial(catalog.transport_identity, principal=trace.principal) if catalog is not None else None
                trace = self._model_journal_call("agent_interaction_turn", self._journal.begin_main_step,
                                                 scope, default, identify)
                if trace.plan_mode != previous_plan_mode:
                    arguments["capabilities"] = self._effective_capabilities(run_ref=run_ref, source_platform=source_platform)
            if trace.final_message is not None:
                return self._recorded_turn_view(trace, self._turn_todo(trace))
            step = trace.preparing_model_step
            if step is None:
                raise ConversationOperationConflict("模型准备没有已持久化的步骤身份")
            if catalog is not None and step.binding.selection is not None:
                prepared = catalog.prepare(step.binding.selection, principal=trace.principal,
                                           expected_transport_id=step.binding.transport_id)
        except ModelSelectionUnavailable as error:
            raise self._model_selection_failure(error) from error
        client = prepared if prepared is not None else self._model_client
        if client is None:
            raise ConversationFailure("当前步骤没有配置模型。", reason_code="model_not_configured",
                                      failure_stage="model_selection", operation="agent_interaction_turn")
        deferred = self._deferred.step(trace) if self._deferred is not None else None
        facts = self._journal.pending_context(trace)
        if facts:
            observations = tuple(ActionObservation(kind="context_evidence",
                action_id=f"injection:{canonical_digest(fact)}", status="succeeded", capability_id="injected_context",
                injected_context=fact) for fact in facts)
            deferred = (DeferredStep(deferred.parent, deferred.notices, (*deferred.inputs, *observations))
                        if deferred is not None else DeferredStep(result_owner(trace), (), observations))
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
            return LoopDecisionProjection(*self._decision_requests.build_decision_request(
                run_ref=run_ref, **source, history_reader=history_reader,
            ))

        try:
            projected = self._context_hooks.before_decision(
                run_ref, build, lambda: arguments.update(current_runtime_inputs()), client.measure_capacity,
            )
        except ModelCapacityRefused as error:
            raise self._capacity_failure(error) from error
        return self._decide_once(projected.request, projected.composition, history=projected.history,
                                 run_ref=run_ref, usage=arguments["usage"],
                                 deferred=deferred, rejected_intervals=rejected_intervals, prepared=prepared)

    def _decide_once(self, request, composition, *, history: InvocationHistoryBinding, run_ref, usage,
                     rejected_intervals: list[ToolCallInterval],
                     deferred: DeferredStep | None = None, prepared: PreparedModelCall | None = None, replaces=None):
        provider_protocol_error = None
        try:
            response = self._generate_model(
                request, run_ref=run_ref, usage=usage, deferred=deferred, history=history, composition=composition,
                prepared=prepared, replaces=replaces)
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
                                               None, effect.operation == "exit_plan_mode")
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
                if response_record.assistant.call_ids:
                    feedback = feedback.before_dispatch(batch=response_record.assistant.call_ids)
            return None, response, composition, feedback
        return decision, response, composition, None

    def _recover_model_costs(self, trace: InteractionTrace) -> InteractionTrace:
        """Reconcile immutable orphan receipts within the budget's existing scope."""
        for source in analysis_traces(trace, self._journal):
            if not any(a.dispatched and a.decode_status is None
                       and (a.failure is None or a.failure.reason == "unknown_result" or a.caller_timed_out)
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
        if (self._deferred is not None and trace.job_result is None
                and (limits := self._journal.budget_limits(parent_task(trace))) is not None):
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
            require_bash_authorization(trace, self._bash_authorization, self._journal)
            if execution_budget(trace, self._journal).unsettled_action_ids:
                raise ConversationFailure(self._prompts.render('conversation.service.unsettled_execution'),
                    reason_code="dependency_unavailable", failure_stage="application_budget")
        if not self._experiment_model_capacity_valid:
            raise ConversationFailure(
                self._prompts.render('conversation.service.model_capacity_missing'),
                reason_code="capacity_profile_mismatch", failure_stage="model_capacity",
            )

    def _model_journal_call(self, operation, callback, *args, **kwargs):
        """Classify IO at the model invocation recording boundary."""
        try:
            return callback(*args, **kwargs)
        except (OSError, ConversationOperationConflict) as error:
            raise ConversationFailure(self._prompts.render('conversation.service.model_journal_incomplete'),
                reason_code="runtime_failure", failure_stage="application_persistence",
                operation=operation) from error

    def _generate_model(self, request, *, run_ref, usage, deferred: DeferredStep | None = None,
                        history: InvocationHistoryBinding | None = None, composition: TurnContextComposition | None = None,
                        prepared: PreparedModelCall | None = None, replaces=None):
        if request.consumer_key is None:
            request = replace(request, consumer_key=request.context_projection_ref)
        try:
            trace = self._journal.get(run_ref)
            scope = ExecutionScope(principal=trace.principal, turn_id=run_ref, session_id=trace.session_id)
            request, continuation = self._model_journal_call(request.operation, self._model_invocations.begin_model_invocation,
                scope, request, deferred=deferred, history=history, composition=composition, replaces=replaces)
            try:
                response = self._send_registered_model(request, continuation, scope, prepared)
            except ModelPredecessorResponseAvailable:
                return self._generate_model(request, run_ref=run_ref, usage=usage, history=history, composition=composition)
            except ModelRetryPending as waiting:
                saved = self._model_journal_call(request.operation, self._model_invocations.wait_for_retry,
                    scope, continuation.invocation_id, waiting.plan)
                if saved.pending_model_retry is None:
                    return self._generate_model(request, run_ref=run_ref, usage=usage, history=history, composition=composition)
                raise ConversationModelRetryWaiting(saved.pending_model_retry, run_ref, scope.session_id) from waiting
            except (ModelCapacityRefused, ModelInvocationUnavailable, ModelInvocationDenied,
                    ModelSelectionUnavailable, StructuredOutputFailure) as failure:
                self._model_journal_call(request.operation, self._model_invocations.finish_model_invocation, scope, continuation.invocation_id,
                    response=getattr(failure, "response", None), failure=failure)
                raise
            self._model_journal_call(request.operation, self._model_invocations.finish_model_invocation, scope, continuation.invocation_id, response=response)
            return response
        except ModelCapacityRefused as error:
            raise self._capacity_failure(error) from error
        except ModelSelectionUnavailable as error:
            raise self._model_selection_failure(error) from error
        except ModelInvocationDenied as error:
            raise ConversationFailure(error.denial.message, reason_code="model_selection_unavailable",
                failure_stage="model_selection", operation=request.operation) from error
        except ModelInvocationUnavailable as exc:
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

    def _send_registered_model(
        self, request: StructuredModelRequest, continuation: ModelInvocationContinuation,
        scope: ExecutionScope, prepared: PreparedModelCall | None,
    ) -> StructuredModelResponse:
        main = request.operation == "agent_interaction_turn"
        catalog = self._session_model_catalog if main else None
        sink = self._model_invocations.recorder(scope, continuation.invocation_id)
        client = self._model_client
        if catalog is not None:
            record = self._journal.get(scope.turn_id).pending_main_decision
            if (record is None or record.invocation_id != continuation.invocation_id
                    or record.step_binding is None or record.step_binding.selection is None):
                raise ConversationOperationConflict("主模型派发缺少本步骤的固定选择")
            recovered = catalog.recover(request, continuation=continuation, response_sink=sink)
            if recovered is not None:
                return recovered
            client = prepared if prepared is not None else catalog.prepare(
                record.step_binding.selection, principal=scope.principal,
                expected_transport_id=record.step_binding.transport_id,
            )
        if client is None:
            raise ConversationFailure("当前调用没有配置模型。", reason_code="model_not_configured",
                                      failure_stage="model_selection", operation=request.operation)
        return client.generate(request, response_sink=sink, continuation=continuation,
            before_send=lambda: self._admit_research_model_call(scope.turn_id, self._journal.get(scope.turn_id).usage,
                main_step=main))

    @staticmethod
    def _model_selection_failure(error: ModelSelectionUnavailable) -> ConversationFailure:
        return ConversationFailure(str(error), reason_code="model_selection_unavailable",
                                   failure_stage="model_selection", operation="agent_interaction_turn")

    def _capacity_failure(self, error: ModelCapacityRefused) -> ConversationFailure:
        return ConversationFailure(
            str(error) if error.reason_code == "history_exchange_unsupported"
            else self._prompts.render('conversation.service.model_capacity_refused'),
            reason_code=error.reason_code, failure_stage="model_capacity", operation=error.operation,
            response=error.response, prior_responses=error.prior_responses,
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
            reason, public_message = provider_failure_message(error.failure.reason)
            unavailable = ConversationFailure(
                public_message,
                reason_code=reason,
                failure_stage=failure_stage,
                operation=error.operation,
                provider_host=error.provider_host,
                provider_status_code=error.status_code,
                provider_diagnostics=error.diagnostics,
                provider_response_complete=error.provider_response_complete,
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
        tools = [tool for tool in tools if turn_allows_tool(trace, tool.name, read_only=tool.read_only,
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

    def _dispatch_boundary(self, trace: InteractionTrace, action: ToolCallProposal) -> DecisionFeedback | None:
        gate = self._goal_gate(trace)
        # A terminal update may have committed before its original tool receipt.
        # Only the goal service can replay that exact invocation and payload.
        if gate == "superseded" or (gate == "wrapup" and action.tool_name != "update_goal"):
            return DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                reason_code="goal_round_inactive", message=self._prompts.get("conversation.goal.round_superseded").template)
        if not turn_allows_tool(trace, action.tool_name, read_only=action.read_only, planning_safe=action.planning_safe):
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
        todo_item,
        pending_intervals: dict[str, ToolCallInterval],
        persist_result: Callable[[_ActionResult, ToolCallInterval], None],
        track_dispatch: bool = False,
        duplicate_await: bool = False,
        earlier_requests: tuple[ToolCallProposal, ...] = (),
    ) -> tuple[list[_ActionResult], MCPApprovalOperation | None]:
        candidates: dict[str, MCPApprovalOperation] = {}
        denied: dict[str, _ActionResult] = {}

        def reject(feedback: DecisionFeedback, started_at: datetime) -> None:
            named = self._name_action_feedback(feedback, actions)
            denied[feedback.action_id] = _ActionResult.rejection(named, started_at, pending_intervals.get(feedback.action_id))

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
        runnable, budget_feedback = self._budget.allocate_actions(
            accepted, usage, prompts=self._prompts, trace=self._journal.get(run_ref),
        )
        for feedback in budget_feedback:
            reject(feedback, allocation_started)
        context = (
            session_id,
            run_ref,
            principal,
            owner,
            source_platform,
        )
        scope = ExecutionScope(principal=principal, turn_id=run_ref, session_id=session_id)

        def accept_group(group: list[ToolCallProposal]) -> dict[str, ToolCallInterval]:
            trace = self._journal.get(run_ref)
            accepted: dict[str, ToolCallInterval] = {}
            direct: list[ToolCallInterval] = []
            started_at = datetime.now(UTC)
            for action in group:
                if (feedback := self._dispatch_boundary(trace, action)) is not None:
                    reject(feedback, started_at)
                    continue
                handler = self._tool_handlers.resolve(action.handler_key)
                policy = self._durable_tools.policy(action.tool_name)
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
            batch = (tuple(accepted),) if len(accepted) > 1 else ()
            if direct or batch:
                self._journal.update(
                    scope,
                    lambda current: current.model_copy(update={
                        "revision": current.revision + 1,
                        "model_decisions": current.decisions_with_tool_intervals(origin, tuple(direct)),
                        "concurrent_batches": (*current.concurrent_batches, *batch),
                    }),
                )
            return accepted

        def settle(action: ToolCallProposal, result: _ActionResult, interval: ToolCallInterval) -> None:
            if isinstance(result.interaction_input, ActionObservation):
                result = replace(result, interaction_input=result.interaction_input.model_copy(update={
                    "todo_item": todo_item, "planning_safe_at_dispatch": action.planning_safe,
                }))
            persist_result(result, interval.settle(datetime.now(UTC)))

        pending = None
        for index, action in enumerate(runnable):
            if action.action_id not in candidates:
                continue
            if (feedback := self._dispatch_boundary(self._journal.get(run_ref), action)) is not None:
                reject(feedback, datetime.now(UTC))
                continue
            pending = candidates[action.action_id]
            runnable = runnable[:index]
            break
        self._dispatch_action_batches(
            [item for item in runnable if item.action_id not in denied], context, origin=origin,
            accept_group=accept_group, settle=settle, reject=reject,
        )
        if pending is not None:
            current = self._journal.get(run_ref)
            if current.has_unsettled_mcp_writes or any(
                isinstance(item, ActionObservation) and item.payload.get("dispatch_settled") is False
                for item in current.inputs[current.require_tool_decision(origin, pending.request_id).input_start:]
            ):
                pause_index = next(i for i, item in enumerate(actions) if item.action_id == pending.request_id)
                for action in actions[pause_index:]:
                    reject(DecisionFeedback(action_id=action.action_id, reason_code="prior_dispatch_unsettled",
                        message=self._prompts.get("conversation.dispatch.unsettled").template), datetime.now(UTC))
                pending = None
            else:
                pause_index = next(i for i, action in enumerate(actions) if action.action_id == pending.request_id)
                actions = actions[:pause_index]
        return [denied[call.action_id] for call in actions if call.action_id in denied], pending

    @staticmethod
    def _step_request_digest(action: ToolCallProposal) -> str:
        return canonical_digest({"tool_name": action.tool_name, "binding": action.binding.model_dump(mode="json"),
                                 "arguments": action.arguments})

    def _dispatch_action_batches(
        self, actions: list[ToolCallProposal], context, *, origin: ModelToolOrigin,
        accept_group: Callable[[list[ToolCallProposal]], dict[str, ToolCallInterval]],
        settle: Callable[[ToolCallProposal, _ActionResult, ToolCallInterval], None],
        reject: Callable[[DecisionFeedback, datetime], None],
    ) -> None:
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

            intervals = accept_group(group)
            group = [item for item in group if item.action_id in intervals]
            results: list[_ActionResult] = []
            if not group:
                continue
            if len(group) == 1:
                item = group[0]
                result = self._execute_one(item, context, origin=origin)
                settle(item, result, intervals[item.action_id])
                results.append(result)
            else:
                with ThreadPoolExecutor(max_workers=len(group)) as pool:
                    futures = {pool.submit(self._execute_one, item, context, origin=origin): item for item in group}
                    failure: Exception | None = None
                    for future in as_completed(futures):
                        item = futures[future]
                        try:
                            result = future.result()
                        except Exception as error:
                            failure = failure or error
                            continue
                        settle(item, result, intervals[item.action_id])
                        results.append(result)
                    if failure is not None:
                        raise failure
            if action is not None and any(
                isinstance(result.interaction_input, ActionObservation)
                and result.interaction_input.payload.get("dispatch_settled") is False
                for result in results
            ):
                skip_started = datetime.now(UTC)
                for item in (action, *remaining):
                    reject(DecisionFeedback(action_id=item.action_id, reason_code="prior_dispatch_unsettled",
                        message=self._prompts.get("conversation.dispatch.unsettled").template,
                        immutable_fields=("action_id",)), skip_started)
                break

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
        committed_action_ids, committed_inputs, candidates,
    ):
        if isinstance(action, ToolCallProposal):
            feedback = self._durable_tools.permission_feedback(action, run_ref=run_ref)
            if feedback is not None:
                return feedback
        if action.action_id in committed_action_ids:
            return self._duplicate_call_feedback(action.action_id)
        if isinstance(action, ToolCallProposal):
            trace = self._journal.get(run_ref)
            # A local MCP loader validates its selection against the freshly filtered directory in handler.admit.
            if (action.handler_key != MCP_LOAD_HANDLER and self._tool_access is not None
                    and not self._tool_access(trace, action.tool_name, action.arguments)):
                return DecisionFeedback(action_id=action.action_id, reason_code="capability_missing",
                    message="该工具或目标超出当前任务授权范围。", disposition="fail_closed")
            handler = self._tool_handlers.resolve(action.handler_key)
            if action.handler_key is not None and handler is None:
                return self._unavailable_tool_handler(action)
            if handler is not None and handler.prepare_approval is not None:
                return self._budget.action_limit_feedback(action, prompts=self._prompts) if self._budget.tool_calls_exhausted(usage, trace) else self._unavailable_tool_handler(action)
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

    def _validate_tool_call(self, call: ToolStepCall, trace: InteractionTrace, candidates: dict[str, MCPApprovalOperation]) -> DecisionFeedback | None:
        action = call.action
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
            execution_scope=call.scope, origin=call.origin, source_platform=call.source_platform,
            expected_binding=action.binding,
        )
        if validation.status == "require_confirmation" or trace.mcp_approvals:
            approval = admit_mcp_approval(call, trace, validation, can_submit=(
                action.handler_key is None and self._durable_tools.policy(action.tool_name) is None
                and self._approval_channel_open(trace)))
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
                    evidence_eligible=False, payload={"ok": False, "error": feedback.message},
                    tool_rejection=ToolRejection(phase="before_dispatch", scope="call", call_ids=(action.action_id,))))
            call = ToolStepCall(action, execution_scope, source_platform, origin)
            handler = self._tool_handlers.resolve(action.handler_key)
            if action.handler_key is not None and handler is None:
                return _ActionResult(action.action_id, self._unavailable_tool_handler(action).before_dispatch())
            if handler is not None and handler.execute is not None:
                return _ActionResult(action.action_id, handler.execute(call))
            request_digest = canonical_digest({"tool_name": action.tool_name, "arguments": action.arguments})
            mcp_write = (
                action.binding.remote_name is not None and not action.read_only
            )
            approval = next((item for item in trace.mcp_approvals if item.request_id == action.action_id), None)
            if (mcp_write or approval is not None) and not begin_mcp_write_dispatch(
                self._journal,
                execution_scope,
                MCPWriteDispatch(action_id=action.action_id, origin=origin, tool_name=action.tool_name,
                                 request_digest=request_digest, binding=action.binding, read_only=action.read_only),
            ):
                return _ActionResult(action.action_id, ActionObservation(
                    kind="tool_result", action_id=action.action_id, capability_id=action.tool_name,
                    status="unknown", evidence_eligible=False, execution_request_digest=request_digest,
                    payload={"ok": False, "error_kind": "unknown", "dispatch_settled": False,
                             "error": self._prompts.get("mcp.write.unknown").template},
                ))
            grant = approval.dispatch_grant(call) if approval is not None else None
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
            fitted, result_view = self._fit_observation_payload(
                result, capability_id=action.tool_name, execution_scope=execution_scope,
                result_contract=result_contract,
                fallback_data=presentation.fallback_data, text_prefix=presentation.text_prefix,
            )
            status = "succeeded" if succeeded else "unknown" if result.get("error_kind") == "unknown" else "failed"
            if status == "unknown" and (mcp_write or grant is not None):
                fitted["dispatch_settled"] = False
            if durable is not None and not succeeded:
                execution = durable.execution_record(self._journal.get(run_ref), action.action_id)
                if execution is not None and execution.receipt is not None and execution.receipt.status == "unknown":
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
                job_output_notice=presentation.job_output_notice if not (result_view and result_view.presentation_error) else None,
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
        todo=None,
        *,
        actions: tuple[ToolCallProposal, ...] = (),
        rejected_intervals: tuple[ToolCallInterval, ...] = (),
    ):
        message = self._prompts.render("conversation.service.execution_budget_limitation")
        inputs.extend(DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                                       reason_code="budget_exhausted", message=message, disposition="fail_closed").before_dispatch()
                      for action in actions)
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
            todo=todo,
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
        todo=None,
        tool_intervals: tuple[ToolCallInterval, ...] = (),
    ):
        final = FinalMessage(disposition="limitation", segments=(ConversationAnswerSegment(text=message),))
        self._commit(
            run_ref, principal, messages, inputs, usage, execution_order, concurrent_batches,
            context_composition, final_message=final, todo=todo, tool_intervals=tool_intervals,
        )
        return ConversationTurnView(
            turn_id=run_ref,
            session_id=session_id,
            disposition="limitation",
            resources=self._deferred_delivery_resources(self._journal.get(run_ref)),
            message=ConversationMessage(
                role="assistant",
                content=final.message,
            ),
            todo=todo,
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
        question: UserQuestion | None = None,
        mcp_approval: MCPApprovalOperation | None = None,
        todo: TodoSnapshot | None = None,
        plan_mode: PlanModeState | None = None,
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
            "questions": (*prior.questions, question) if question is not None else prior.questions,
            "mcp_approvals": (*prior.mcp_approvals, mcp_approval) if mcp_approval else prior.mcp_approvals,
            "preparing_model_step": None if final_message is not None else prior.preparing_model_step,
            "timing": prior.timing.finish() if final_message is not None and prior.timing else prior.timing,
            "todo_revisions": (*prior.todo_revisions, todo) if todo is not None and todo != prior.todo
                and todo.ref.writer_turn_id == run_ref else prior.todo_revisions,
            "plan_mode": plan_mode if plan_mode is not None else prior.plan_mode,
        })
        try:
            if deferred_wait is not None:
                wait_start = next(record.input_start for record in next_trace.model_decisions if record.step_no == step_no)

                def commit_wait(_current: InteractionTrace, ready: bool) -> InteractionTrace:
                    recorded = tuple(item.model_copy(update={"payload": {**item.payload, "data": {
                        **item.payload["data"], "wait_status": "ready" if ready else "registered",
                    }}}) if isinstance(item, ActionObservation) and item.capability_id == AWAIT_RESULTS
                        and item.status == "succeeded" else item for item in next_trace.inputs[wait_start:])
                    return next_trace.model_copy(update={"inputs": (*next_trace.inputs[:wait_start], *recorded)})

                self._journal.register_wait(ExecutionScope(principal=principal, turn_id=run_ref, session_id=prior.session_id),
                    parent_task(prior), deferred_wait, commit_wait)
            else:
                self._journal.put(next_trace)
        except ConversationSteeringPending:
            self._journal.put(next_trace.model_copy(update={
                "final_message": None,
                "timing": prior.timing,
                "todo_revisions": prior.todo_revisions,
            }))
            raise


__all__ = [
    "DecisionPreparer",
    "ConversationOperationConflict",
    "ConversationOperationNotFound",
    "ConversationService",
    "ConversationFailure",
    "InMemoryInteractionJournal",
]
