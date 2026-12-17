from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from personal_agent.kernel.contracts.answer_result import AnswerProtocolVersion
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.policy import PolicyDecisionEvent
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
)
from personal_agent.kernel.observability import PolicyDecisionRecorder
from personal_agent.kernel.prompt_registry import PromptCatalog

from .answer_results import DirectAnswerResult
from .approvals import ApprovalDecision, ApprovalDecisionReceipt
from .contributions import ParentServices
from .execution_profile import ExecutionProfiles
from .resource_policy import ResourcePolicy
from .budget import deadline_elapsed
from .deferred_runtime import parent_task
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
from .models import (
    ArtifactSourceInput,
    CommittedUsage,
    ConversationMessage,
    ConversationSessionSummary,
    ConversationTurnView,
    DelegatedTurnSource,
    InteractionTrace,
    SessionId,
    TurnInputSource,
    WebFollowupSource,
)
from .plan_mode import direct_user_task as plan_review_available
from .ports import InteractionArtifactPort
from .goal_rounds import GoalRounds
from .session_goal import GoalRoundSource
from .session_inbox import submitted_turn_id
from .session_tools import SessionTools
from .step_settlement import TurnProgress
from .turn_timing import TurnTiming
from .user_questions import ClarificationReply
from .workspace_changes import WorkspaceChangeService, resume_workspace_changes


@dataclass(frozen=True, slots=True)
class InteractionChannels:
    """One availability policy for the running step and for durable wait recovery."""

    available: Callable[[AuthenticatedPrincipal, str], bool]
    test_mode: bool
    workspace_changes: WorkspaceChangeService | None

    def can_ask(self, trace: InteractionTrace) -> bool:
        return plan_review_available(trace) and self.question_channel_open(trace.principal, trace.source_platform)

    def question_channel_open(self, principal: AuthenticatedPrincipal, platform: str) -> bool:
        return not self.test_mode and self.available(principal, platform)

    def approval_channel_available(self, principal: AuthenticatedPrincipal, source_platform: str, *,
                                   workspace_session: SessionId | None = None) -> bool:
        if workspace_session is not None:
            owner = self.workspace_changes
            if owner is None or (principal, workspace_session) != (owner.binding.principal, owner.binding.session_id):
                return False
        return source_platform == "web" and self.question_channel_open(principal, source_platform)

    def approval_channel_open(self, trace: InteractionTrace) -> bool:
        return plan_review_available(trace) and self.approval_channel_available(
            trace.principal, trace.source_platform,
            workspace_session=trace.session_id if trace.pending_workspace_approval is not None else None)


class ConversationService:
    """Own session entry, writer coordination, validation and turn recovery."""

    def __init__(
        self, *, run_turn: Callable[[InteractionTrace], ConversationTurnView],
        agent_events: AgentEvents, calls: ModelCalls, delivery: FinalDelivery,
        channels: InteractionChannels, tools: SessionTools, services: ParentServices,
        profiles: ExecutionProfiles, rounds: GoalRounds, job_results: JobResultTurns | None,
        journal: InMemoryInteractionJournal, resources: ResourcePolicy,
        answer_result: DirectAnswerResult, artifact_port: InteractionArtifactPort,
        policy_decisions: PolicyDecisionRecorder, prompts: PromptCatalog,
    ) -> None:
        self._run_turn = run_turn
        self.agent_events = agent_events
        self.channels = channels
        self._calls = calls
        self._delivery = delivery
        self._tools = tools
        self._profiles = profiles
        self._rounds = rounds
        self._job_results = job_results
        self._journal = journal
        self._resources = resources
        self._answer_result = answer_result
        self._artifact_port = artifact_port
        self._policy_decisions = policy_decisions
        self._prompts = prompts
        self._skill_tools = services.skill_tools
        self._deferred = services.deferred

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
        if self._rounds.goals is None or session_id.startswith("child_"):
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
            prepared = self._rounds.prepare(principal, session_id, self._journal, tail, job_origin,
                                            jobs_enabled=self._deferred is not None)
            if prepared is None:
                return False
            self._respond(session_id=session_id, principal=principal, source_platform="web",
                message=ConversationMessage(role="system", content=prepared.instruction),
                goal_round=prepared.source, goal_job_origin=prepared.binding, input_artifact_refs=prepared.attachments,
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
                if not self._resources.may_resume(origin):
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
            view = self._delivery.recorded_turn_view(tail, validate_delivery=False)
            if view is None or view.pending_interaction is not None:
                return None
            self._validate_turn_input(origin, origin.session_id, list(origin.messages), origin.principal,
                                      origin.source_platform, origin.input_artifact_refs)
            result = self._job_results.prepare(origin, tail, view.message)
            if result is None or not self._journal.assign_job_result(result):
                return None
            return self.respond(**arguments, turn_id=result.turn_id)

    def answer_question(self, *, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: str,
                        request_id: str, answer: str) -> ClarificationReply:
        scope = ExecutionScope(principal=principal, session_id=session_id, turn_id=turn_id)
        reply = ClarificationReply(request_id=request_id, answer=answer)
        return self._journal.answer_question(scope, reply, can_ask=self.channels.can_ask)

    def refresh_waiting_interaction(self, trace: InteractionTrace) -> InteractionTrace:
        if trace.awaiting_approval:
            return self._journal.refresh_approval(trace, available=self.channels.approval_channel_open)
        if trace.pending_question is not None:
            return self._journal.refresh_question(trace, can_ask=self.channels.can_ask)
        return trace

    def recover_web_turn(self, trace: InteractionTrace) -> ConversationTurnView | None:
        refreshed = self.refresh_waiting_interaction(trace)
        if refreshed.revision != trace.revision and refreshed.final_message is not None:
            return self._delivery.recorded_turn_view(refreshed)
        trace = refreshed
        if (trace.source_platform != "web" or trace.final_message is not None
                or trace.has_unsettled_commands
                or self._delivery.recorded_turn_view(trace) is not None):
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
        return self._delivery.recorded_turn_view(trace, validate_delivery=False)

    def _finish_interrupted_goal(self, tail: InteractionTrace) -> bool:
        if (tail.goal_round is None or tail.source_platform != "web" or tail.final_message is not None
                or self._rounds.check(tail) == "active" or self._journal.active_work(parent_task(tail))
                or self._delivery.recorded_turn_view(tail) is not None):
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
            run_ref = self._rounds.turn_id(principal, session_id, goal_round)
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
                        return self._delivery.recorded_turn_view(trace)
                    raise
                except ConversationFailure as error:
                    trace = self._journal.get(run_ref)
                    if trace is not None and trace.failure is not None and trace.failure.reason_code == "turn_stopped":
                        return self._delivery.recorded_turn_view(trace)
                    if error.failure_stage == "model_selection" and self.settle_host_failure(run_ref, error):
                        settled = self._journal.get(run_ref)
                        return self._delivery.recorded_turn_view(settled)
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
                                    TurnProgress.resume(self._journal.get(run_ref)), str(error))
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
                source_platform != "web" or self._rounds.goals is None
                or self._rounds.goals.get(principal, session_id).goal is None
            ):
                raise ConversationOperationNotFound("会话不存在")
            return [message]
        if create_session:
            raise ConversationOperationConflict("会话已存在")
        self._tools.require_binding(tail)
        if (message.role == "user" and source_platform == "web" and self._rounds.goals is not None
                and self._finish_interrupted_goal(tail)):
            tail = self._journal.get(tail.turn_id)
        tail = self.refresh_waiting_interaction(tail)
        view = self._delivery.recorded_turn_view(tail)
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
        view = self._delivery.recorded_turn_view(prior)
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
        self._profiles.require_binding(prior)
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
        if not self._calls.configured:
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
                if ref.resource_type != "artifact" or ref.owner != principal:
                    raise PermissionError("initial Artifact reference is not authorized")
                sources.append(ArtifactSourceInput(resource=self._artifact_port.resource_item(
                    ref, principal=principal, owner=principal)))
            now = datetime.now(UTC)
            limits = self._profiles.bind(principal, session_id, input_artifact_refs, input_source,
                                         activation_deadline, now, inherit=tail if goal_round is not None else None)
            inherited_read_only = False
            direct_goal_command = None
            if goal_round is not None:
                inherited_read_only, direct_goal_command = self._rounds.inheritance(
                    principal, session_id, goal_round, tail, self._journal)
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
                agent_binding=self._tools.binding,
                skill_scope_digest=skill_scope_digest,
                turn_id=run_ref, session_id=session_id, principal=principal,
                source_platform=source_platform,
                deferred_deadline_at=(self._resources.deferred_deadline(now)
                                      if self._deferred is not None else None),
                messages=tuple(messages), input_artifact_refs=tuple(input_artifact_refs), inputs=tuple(sources),
                usage=CommittedUsage(provider_usage_complete=True, model_calls=0, input_tokens=0, output_tokens=0),
                deployment_digest=limits.deployment_digest,
                bash_authorization_digest=limits.bash_authorization_digest,
                run_deadline_at=limits.deadline, max_execution_seconds=limits.max_seconds,
            )
            self._journal.put(prior)
            if on_registered is not None:
                on_registered(run_ref)
        self._validate_turn_input(prior, session_id, messages, principal, source_platform, input_artifact_refs)
        prior = self.refresh_waiting_interaction(prior)
        prior = self._calls.recover_model_costs(prior)
        prior = resume_workspace_changes(prior, self._journal, self.channels.workspace_changes,
            permitted=lambda trace: self.channels.approval_channel_open(trace) and not trace.execution_restrictions
            and self._resources.permits_dispatch(trace))
        if self._deferred is not None and prior.final_message is None and prior.job_result is None:
            self._journal.resume_deferred(ExecutionScope(principal=principal, session_id=session_id, turn_id=run_ref),
                parent_task(prior), steering=bool(self._journal.pending_steering(run_ref)))
            prior = self._journal.get(run_ref)
        existing_view = self._delivery.recorded_turn_view(prior)
        if existing_view is not None:
            return existing_view
        plan = prior.pending_model_retry
        if plan is not None and datetime.now(UTC) < plan.retry_at and not deadline_elapsed(prior.run_deadline_at):
            raise ConversationModelRetryWaiting(plan, run_ref, session_id)
        return self._run_turn(prior)

    def list_sessions(self, *, principal: AuthenticatedPrincipal) -> tuple[ConversationSessionSummary, ...]:
        return self._journal.list_sessions(principal=principal)

    def turn_view(self, turn_id: str, *, principal: AuthenticatedPrincipal) -> ConversationTurnView | None:
        trace = self.trace(turn_id, principal=principal)
        if trace is None:
            raise ConversationOperationNotFound("轮次不存在")
        return self._delivery.recorded_turn_view(trace)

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

    def decide_approval(self, *, session_id: SessionId, turn_id: str, principal: AuthenticatedPrincipal,
                        request_id: str, command_digest: str, decision: ApprovalDecision) -> ApprovalDecisionReceipt:
        reply = ApprovalDecisionReceipt(request_id=request_id, command_digest=command_digest, decision=decision)
        scope = ExecutionScope(principal=principal, session_id=session_id, turn_id=turn_id)

        return self._journal.decide_approval(scope, reply, available=self.channels.approval_channel_open)



__all__ = [
    "ConversationOperationConflict",
    "ConversationOperationNotFound",
    "ConversationService",
    "ConversationFailure",
    "InMemoryInteractionJournal",
]
