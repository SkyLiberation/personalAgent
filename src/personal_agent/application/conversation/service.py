from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256

from personal_agent.capabilities.events import CapabilityEvents
from personal_agent.application.bash_execution.models import BashExecutionAuthorization
from personal_agent.application.retrieval_experiment.models import RetrievalDeployment
from personal_agent.capabilities.contracts.model import (
    SessionModelCatalog,
    StructuredModelClient,
)
from personal_agent.kernel.contracts.answer_result import (
    AnswerProtocolVersion,
    AnswerResultConfig,
)
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.policy import PolicyDecisionEvent
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
)
from personal_agent.kernel.observability import PolicyDecisionRecorder
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS

from .answer_results import DirectAnswerResult
from .approvals import ApprovalDecision, ApprovalDecisionReceipt
from .bash_authorization import delegated_bash_parent, require_bash_authorization
from .budget import ConversationBudget, deadline_elapsed
from .decision_request import DecisionRequestBuilder
from .deferred_runtime import DeferredConversation, parent_task
from .errors import (
    ConversationFailure,
    ConversationInputError,
    ConversationModelRetryWaiting,
    ConversationOperationConflict,
    ConversationOperationNotFound,
    ConversationSteeringPending,
    ConversationTurnBlocked,
    ConversationTurnPending,
    ConversationWriterBusy,
)
from .final_delivery import FinalDelivery
from .job_result_turns import JobResultTurns
from .journal import InMemoryInteractionJournal
from .agent_events import AgentEvents
from .model_calls import ModelCalls
from .model_decision import ModelDecisions
from .model_invocations import (
    ConversationModelInvocations,
    InMemoryModelInvocationOriginals,
    ModelInvocationOriginals,
)
from .models import (
    ArtifactSourceInput,
    CommittedUsage,
    ConversationMessage,
    ConversationSessionSummary,
    ConversationTurnView,
    DelegatedTurnSource,
    InteractionTrace,
    LoopBudgetPolicy,
    SessionId,
    TurnInputSource,
    WebFollowupSource,
)
from .plan_mode import direct_user_task as plan_review_available
from .ports import InteractionArtifactPort
from .request_hooks import (
    ContextHooksFactory,
    ConversationContextHooks,
)
from .research_delivery import ResearchExperimentCompletionUseCase
from .session_goal import GoalRoundPolicy, GoalRoundSource, SessionGoalService
from .session_inbox import submitted_turn_id
from .session_tools import SessionToolsFactory
from .skill_tool import SkillToolContribution
from .step_settlement import StepSettlement, TurnProgress
from .task_context import TaskContext
from .todo import TodoSnapshot
from .todo_tools import todo_for_turn
from .tool_batch import ToolBatch
from .tool_execution import ToolExecution
from .turn_loop import TurnLoop
from .turn_timing import TurnTiming
from .user_questions import ClarificationReply
from .workspace_changes import (
    WorkspaceChangeService,
    settle_unavailable_workspace,
)


class ConversationService:
    """Own session entry, writer coordination, validation and turn recovery."""

    def __init__(
        self,
        model_client: StructuredModelClient | None,
        *,
        session_model_catalog: SessionModelCatalog | None = None,
        interaction_channel_available: Callable[[AuthenticatedPrincipal, str], bool] | None = None,
        session_tools_factory: SessionToolsFactory,
        deferred: DeferredConversation | None = None,
        runtime_checkpoint: Callable[[InteractionTrace], None] | None = None,
        session_goals: SessionGoalService | None = None,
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
        skill_tools: SkillToolContribution | None = None,
        context_hooks_factory: ContextHooksFactory | None = None,
        capability_events: CapabilityEvents | None = None,
        prompts: PromptCatalog = DEFAULT_PROMPTS,
    ) -> None:
        if (journal is None) != (model_originals is None):
            raise ValueError("Conversation Journal and model originals must be configured together")
        self._model_client = model_client
        self._session_model_catalog = session_model_catalog
        self._interaction_channel_available = interaction_channel_available or (lambda principal, platform: False)
        self._prompts = prompts
        self._policy_decisions = policy_decisions or PolicyDecisionRecorder()
        self._skill_tools = skill_tools
        self._artifact_port = artifact_port
        self._experiment_deployment = experiment_deployment
        self._bash_authorization = bash_authorization
        self._answer_result = (
            replace(answer_result, prompts=prompts) if answer_result is not None
            else DirectAnswerResult(AnswerResultConfig(), prompts=prompts)
        )
        self._workspace_changes = workspace_changes
        self._journal = journal or InMemoryInteractionJournal()
        self._deferred = deferred
        self._job_results = (JobResultTurns(self._journal, prompts, deferred.config.max_result_wakeups)
                             if deferred is not None else None)
        self._session_goals = session_goals
        model_invocations = ConversationModelInvocations(
            self._journal, model_originals if model_originals is not None else InMemoryModelInvocationOriginals(),
        )
        if budget is not None and (budget.journal is not self._journal
                                   or budget.bash_authorization != bash_authorization):
            raise ValueError("预算治理必须使用本对话的 Journal 和 Bash 授权")
        self._budget = budget or ConversationBudget(LoopBudgetPolicy(), self._journal, bash_authorization)
        settlement = StepSettlement(
            journal=self._journal,
            model_invocations=model_invocations,
            artifact_port=self._artifact_port,
            prompts=self._prompts,
        )
        self._calls = ModelCalls(
            capability_events=capability_events or CapabilityEvents(),
            journal=self._journal,
            model_invocations=model_invocations,
            model_client=self._model_client,
            session_model_catalog=self._session_model_catalog,
            runtime_checkpoint=runtime_checkpoint,
            budget=self._budget,
            deferred=self._deferred,
            prompts=self._prompts,
            bash_authorization=self._bash_authorization,
            experiment_model_capacity_valid=experiment_model_capacity_valid,
        )
        context_hooks = context_hooks_factory(
            generate=lambda request, run_ref, history: self._calls.generate_model(
                request, run_ref=run_ref, usage=self._journal.get(run_ref).usage, history=history),
            record_usage=self._calls.record_model_usage,
        ) if context_hooks_factory is not None else ConversationContextHooks()
        self._agent_events = AgentEvents(prompts, self._journal.subscriptions,
                                         context=context_hooks, goal=GoalRoundPolicy(session_goals))
        self._delivery = FinalDelivery(
            agent_events=self._agent_events,
            journal=self._journal,
            settlement=settlement,
            deferred=self._deferred,
            answer_result=self._answer_result,
            prompts=self._prompts,
            experiment_completion=experiment_completion,
            artifact_port=self._artifact_port,
            model_invocations=model_invocations,
        )
        self._tools = session_tools_factory(
            lambda call: task.effective_capabilities(run_ref=call.scope.turn_id, source_platform=call.source_platform),
            context_hooks.validate_history_resource, self.can_ask,
        )
        task = TaskContext(
            journal=self._journal,
            tools=self._tools,
        )
        decision_requests = DecisionRequestBuilder(
            journal=self._journal, budget=self._budget, tools=self._tools,
            answer_result=self._answer_result, prompts=self._prompts,
            model_invocations=model_invocations, deferred=self._deferred, job_results=self._job_results,
            session_goals=self._session_goals, runtime_checkpoint=runtime_checkpoint,
            task_turns=task.task_turns,
            agent_events=self._agent_events,
        )
        decisions = ModelDecisions(
            journal=self._journal,
            calls=self._calls,
            task=task,
            settlement=settlement,
            decision_requests=decision_requests,
            agent_events=self._agent_events,
            deferred=self._deferred,
            answer_result=self._answer_result,
            tools=self._tools,
            prompts=self._prompts,
            action_diagnostics_reveal_field_names=action_diagnostics_reveal_field_names,
            delivery=self._delivery,
        )
        execution = ToolExecution(
            journal=self._journal,
            settlement=settlement,
            tools=self._tools,
            budget=self._budget,
            prompts=self._prompts,
            artifact_port=self._artifact_port,
            can_ask=self.can_ask,
            approval_channel_open=self._approval_channel_open,
            goal_gate=self._agent_events.goal,
        )
        batch = ToolBatch(
            journal=self._journal,
            settlement=settlement,
            delivery=self._delivery,
            execution=execution,
            task=task,
            calls=self._calls,
            budget=self._budget,
            prompts=self._prompts,
            deferred=self._deferred,
        )
        self._loop = TurnLoop(
            journal=self._journal,
            prompts=self._prompts,
            budget=self._budget,
            calls=self._calls,
            decisions=decisions,
            delivery=self._delivery,
            agent_events=self._agent_events,
            batch=batch,
        )

    @property
    def agent_events(self) -> AgentEvents:
        return self._agent_events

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
    ) -> ConversationTurnView:
        return self._respond(
            session_id=session_id, principal=principal, source_platform=source_platform, message=message,
            turn_id=turn_id, client_request_id=client_request_id, create_session=create_session,
            input_source=(WebFollowupSource(client_request_id=client_request_id)
                          if source_platform == "web" and message is not None and client_request_id else None),
            input_artifact_refs=input_artifact_refs, on_registered=on_registered,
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
                        or tail.has_unsettled_commands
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
            if (tail.final_message is None or tail.has_unsettled_commands
                    or any(item.receipt is None or item.receipt.status == "unknown" for item in tail.workspace_changes)):
                return None
            view = self._delivery.recorded_turn_view(tail, self._turn_todo(tail), validate_delivery=False)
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

    def recover_web_turn(self, trace: InteractionTrace) -> ConversationTurnView | None:
        refreshed = self.refresh_waiting_interaction(trace)
        if refreshed.revision != trace.revision and refreshed.final_message is not None:
            return self._delivery.recorded_turn_view(refreshed, self._turn_todo(refreshed))
        trace = refreshed
        if (trace.source_platform != "web" or trace.final_message is not None
                or trace.has_unsettled_commands
                or self._delivery.recorded_turn_view(trace, self._turn_todo(trace)) is not None):
            return None
        return self.respond(principal=trace.principal, session_id=trace.session_id, turn_id=trace.turn_id)

    def settle_host_failure(self, turn_id: str, failure: ConversationFailure) -> bool:
        trace = self._journal.get(turn_id)
        if (trace is None or trace.final_message is not None
                or failure.failure_stage == "application_persistence" or trace.has_unsettled_commands
                or any(item.receipt is None or item.receipt.status == "unknown" for item in trace.workspace_changes)
                or trace.has_unsettled_mcp_writes):
            return False
        self._journal.put(trace.with_failure(failure.public_detail), expected_revision=trace.revision)
        return True

    def stop_web_turn(self, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: str) -> ConversationTurnView:
        trace = self._journal.stop_waiting_turn(ExecutionScope(
            principal=principal, session_id=session_id, turn_id=turn_id))
        return self._delivery.recorded_turn_view(trace, self._turn_todo(trace), validate_delivery=False)

    def _finish_interrupted_goal(self, tail: InteractionTrace) -> bool:
        if (tail.goal_round is None or tail.source_platform != "web" or tail.final_message is not None
                or self._agent_events.goal(tail) == "active" or self._journal.active_work(parent_task(tail))
                or self._delivery.recorded_turn_view(tail, self._turn_todo(tail)) is not None):
            return False
        self.respond(session_id=tail.session_id, principal=tail.principal, source_platform="web", turn_id=tail.turn_id)
        return True

    def _respond(
        self, *, session_id: SessionId, principal: AuthenticatedPrincipal, source_platform: str,
        message: ConversationMessage | None = None, turn_id: str | None = None,
        client_request_id: str | None = None, create_session: bool | None = False,
        input_artifact_refs: tuple[ResourceRef, ...] = (), on_registered: Callable[[str], None] | None = None,
        goal_round: GoalRoundSource | None = None,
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
                        goal_round=prior.goal_round if prior is not None else goal_round,
                        goal_job_origin=prior.goal_job_origin if prior is not None else goal_job_origin,
                        input_source=input_source,
                        activation_deadline=activation_deadline,
                        requested_session_creation=create_session if message is not None and message.role == "user" else None,
                    )
                except ConversationOperationConflict:
                    trace = self._journal.get(run_ref)
                    if trace is not None and trace.failure is not None and trace.failure.reason_code == "turn_stopped":
                        return self._delivery.recorded_turn_view(trace, self._turn_todo(trace))
                    raise
                except ConversationFailure as error:
                    trace = self._journal.get(run_ref)
                    if trace is not None and trace.failure is not None and trace.failure.reason_code == "turn_stopped":
                        return self._delivery.recorded_turn_view(trace, self._turn_todo(trace))
                    if error.failure_stage == "model_selection" and self.settle_host_failure(run_ref, error):
                        settled = self._journal.get(run_ref)
                        return self._delivery.recorded_turn_view(settled, settled.todo)
                    research_bound = trace is not None and trace.bash_profile_digest is not None
                    if error.failure_stage in {"model_capacity", "application_budget"} or research_bound:
                        if trace is not None and trace.principal == principal:
                            usage = trace.usage
                            for response in error.prior_responses:
                                usage = self._calls.record_model_usage(usage, response)
                            if error.response is not None:
                                usage = self._calls.record_model_usage(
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
                                return self._delivery.limitation(
                                    TurnProgress.resume(self._journal.get(run_ref), trace.todo), str(error))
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
        view = self._delivery.recorded_turn_view(tail, self._turn_todo(tail))
        unresolved_workspace = any(
            item.receipt is None or item.receipt.status == "unknown" for item in tail.workspace_changes
        )
        if (view is None or view.disposition in {"confirmation_required", "waiting_results", "plan_ready", "question_required"}
                or view.pending_interaction is not None
                or unresolved_workspace or tail.has_unsettled_commands):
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
            prior = self._calls.recover_model_costs(prior)
        view = self._delivery.recorded_turn_view(prior, self._turn_todo(prior))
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
        self._tools.require_binding(prior)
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

    def _respond_locked(self, **arguments) -> ConversationTurnView:
        while True:
            try:
                return self._open_or_resume(**arguments)
            except ConversationSteeringPending:
                # The candidate was journaled without publishing its answer.
                continue

    def _open_or_resume(
        self,
        *,
        session_id: SessionId,
        messages: list[ConversationMessage],
        principal: AuthenticatedPrincipal,
        source_platform: str = "web",
        turn_id: str,
        input_artifact_refs: tuple[ResourceRef, ...] = (),
        on_registered: Callable[[str], None] | None = None,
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
                tool_profile_binding=self._tools.binding,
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
        prior = self._calls.recover_model_costs(prior)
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
        existing_view = self._delivery.recorded_turn_view(prior, todo)
        if existing_view is not None:
            return existing_view
        plan = prior.pending_model_retry
        if plan is not None and datetime.now(UTC) < plan.retry_at and not deadline_elapsed(prior.run_deadline_at):
            raise ConversationModelRetryWaiting(plan, run_ref, session_id)
        return self._loop.run(prior, todo)

    def list_sessions(self, *, principal: AuthenticatedPrincipal) -> tuple[ConversationSessionSummary, ...]:
        return self._journal.list_sessions(principal=principal)

    def turn_view(self, turn_id: str, *, principal: AuthenticatedPrincipal) -> ConversationTurnView | None:
        trace = self.trace(turn_id, principal=principal)
        if trace is None:
            raise ConversationOperationNotFound("轮次不存在")
        return self._delivery.recorded_turn_view(trace, self._turn_todo(trace))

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



__all__ = [
    "ConversationOperationConflict",
    "ConversationOperationNotFound",
    "ConversationService",
    "ConversationFailure",
    "InMemoryInteractionJournal",
]
