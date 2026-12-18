"""Route Web inputs and controls. Wake the driver only at the owning operation boundary."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.approvals import (
    ApprovalDecision,
    ApprovalDecisionReceipt,
)
from personal_agent.application.conversation.errors import (
    ConversationInputError,
    ConversationOperationConflict,
    ConversationOperationNotFound,
)
from personal_agent.application.conversation.injected_context import (
    TEAM_PRODUCER,
    ContextDelivery,
    ContextFact,
    InjectedContext,
    ProducerId,
)
from personal_agent.application.conversation.models import ConversationTurnView
from personal_agent.application.conversation.plan_mode import (
    PlanModeCommand,
    PlanModeSelection,
    PlanReviewResolution,
    PlanReviewVote,
)
from personal_agent.application.conversation.service import ConversationService
from personal_agent.application.conversation.session_goal import (
    SessionGoalService,
    SessionGoalView,
    is_goal_command,
)
from personal_agent.application.conversation.session_inbox import (
    FollowupInput,
    SessionInput,
    SessionInputReceipt,
)
from personal_agent.application.conversation.user_questions import ClarificationReply
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
    SessionId,
    TurnId,
)
from personal_agent.kernel.contracts.tool import PluginName
from personal_agent.orchestration.session_host import SessionHost
from personal_agent.plugins.core.agent.plugin import Agents
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData
from personal_agent.plugins.core.session_data.operations import (
    PlanModeStore,
    SessionInputs,
)
from personal_agent.plugins.interaction.controls import supports_plan


class LoopInbox:
    def __init__(
        self, history: ReadonlySessionData, inputs: SessionInputs, plans: PlanModeStore, agents: Agents, artifacts: ArtifactService,
        goals: SessionGoalService | None, host: SessionHost, *,
        wake: Callable[[AuthenticatedPrincipal, SessionId], None], goal_presets: frozenset[PluginName], test_mode: bool,
    ) -> None:
        self._history = history
        self._inputs = inputs
        self._plans = plans
        self._agents = agents
        self._artifacts = artifacts
        self._goals = goals
        self._goal_presets = goal_presets
        self._host = host
        self._wake = wake
        self._test_mode = test_mode

    def _has_goal(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> bool:
        return self._goals is not None and self._goals.get(principal, session_id).goal is not None

    def check_attachments(self, principal: AuthenticatedPrincipal, refs: tuple[ResourceRef, ...]) -> None:
        if len(set(refs)) != len(refs):
            raise ConversationInputError("输入附件引用重复")
        for ref in refs:
            if ref.resource_type != "artifact" or ref.owner != principal:
                raise PermissionError("输入附件未经授权")
            self._artifacts.describe_upload(ref, principal=principal, owner=principal)

    def bind_producer(
        self, producer: ProducerId,
    ) -> Callable[[AuthenticatedPrincipal, SessionId, ContextFact], ContextDelivery]:
        """Bind one trusted source. Its facts wait for an eligible step without waking the host."""
        if producer == TEAM_PRODUCER:
            raise ValueError("团队消息来源由会话运行时保留")

        def inject(principal: AuthenticatedPrincipal, session_id: SessionId, fact: ContextFact) -> ContextDelivery:
            self._host.authorize_web(principal)
            if session_id.startswith("child_"):
                raise ConversationOperationNotFound("会话不存在")
            return self._inputs.inject_context(
                principal, session_id, InjectedContext(producer=producer, **fact.model_dump()),
                goal_session_exists=self._has_goal(principal, session_id),
            )

        return inject

    def submit(self, principal: AuthenticatedPrincipal, session_id: SessionId, item: SessionInput) -> SessionInputReceipt:
        self._host.authorize_web(principal)
        receipt = self._enqueue(principal, session_id, item)
        if receipt.state == "queued":
            self._wake(principal, session_id)
        return receipt

    def _enqueue(self, principal: AuthenticatedPrincipal, session_id: SessionId, item: SessionInput) -> SessionInputReceipt:
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")
        if isinstance(item, FollowupInput):
            command, *task = item.text.lstrip().split(None, 1)
            if command == "/plan":
                if not task:
                    raise ConversationInputError("请通过会话规划入口设置下一个任务为先审方案")
                item = item.model_copy(update={"text": task[0], "plan_mode": True})
        existing = self._history.session_input(principal, session_id, item.client_request_id, replay=item)
        if existing is not None:
            return existing
        if is_goal_command(item.text):
            raise ConversationInputError("请通过会话 Goal 入口提交命令")
        if isinstance(item, FollowupInput):
            self.check_attachments(principal, item.input_artifact_refs)
        binding = self._agents.binding(principal, session_id, item.preset if isinstance(item, FollowupInput) else None)
        if isinstance(item, FollowupInput) and item.plan_mode and not supports_plan(binding):
            raise ConversationInputError("当前预设不支持计划审阅")
        return self._inputs.submit_session_input(principal, session_id, item, binding=binding,
            goal_session_exists=self._has_goal(principal, session_id))

    def set_plan_mode(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                      command: PlanModeCommand) -> PlanModeSelection:
        self._host.authorize_web(principal)
        if command.action == "enter" and self._test_mode:
            raise ConversationOperationConflict("当前配置没有可回交规划决定的交互入口")
        if not self._host.entry_allowed(principal, "web"):
            raise PermissionError("当前身份无法操作 Web 会话规划")
        if not supports_plan(self._agents.binding(principal, session_id)):
            raise ConversationInputError("当前预设不支持计划审阅")
        result = self._plans.request_plan_mode(principal, session_id, command)
        if result.target_turn_id is not None and result.state != "refused":
            self._wake(principal, session_id)
        return result

    def inputs(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, *, after: int, limit: int,
    ) -> tuple[SessionInputReceipt, ...]:
        self._host.preflight_web(principal)
        return self._history.session_inputs(principal, session_id, after=after, limit=limit,
            goal_session_exists=self._has_goal(principal, session_id))

    def receipt(self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str) -> SessionInputReceipt:
        self._host.preflight_web(principal)
        item = self._history.session_input(principal, session_id, request_id)
        if item is None:
            raise ConversationOperationNotFound("输入不存在")
        return item

    def withdraw(self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str) -> SessionInputReceipt:
        self._host.authorize_web(principal)
        receipt = self._inputs.withdraw_session_input(principal, session_id, request_id)
        self._wake(principal, session_id)
        return receipt

    @property
    def goal_enabled(self) -> bool:
        return bool(self._goal_presets)

    def session_goal(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, command: str | None,
    ) -> SessionGoalView:
        if command is None:
            self._host.preflight_web(principal)
        else:
            self._host.authorize_web(principal)
        if (session_id.startswith("child_") or self._goals is None
                or self._agents.binding(principal, session_id).id not in self._goal_presets):
            raise ConversationOperationNotFound("会话 Goal 不可用")
        if command is None or command.strip().lower() == "/goal":
            return self._goals.get(principal, session_id)
        view = self._goals.command(principal, session_id, command)
        self._wake(principal, session_id)
        return view

    @contextmanager
    def resume(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, preset: str | None,
    ) -> Iterator[ConversationService]:
        """An authorized direct resume can release work even when it ends in a wait."""
        try:
            yield self._agents.root(principal, session_id, preset)
        finally:
            self._wake(principal, session_id)

    @contextmanager
    def _control(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> Iterator[ConversationService]:
        """Only a successful operation can wake a session waiting for user input."""
        self._host.authorize_web(principal)
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("轮次不存在")
        yield self._agents.root(principal, session_id)
        self._wake(principal, session_id)

    def stop(self, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: TurnId) -> ConversationTurnView:
        with self._control(principal, session_id) as service:
            return service.stop_web_turn(principal, session_id, turn_id)

    def answer_plan_review(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: TurnId, request_id: str,
        vote: PlanReviewVote,
    ) -> PlanReviewResolution:
        with self._control(principal, session_id) as service:
            scope = ExecutionScope(principal=principal, session_id=session_id, turn_id=turn_id)
            return self._plans.resolve_plan_review(
                scope, request_id, vote, channel_available=service.channels.question_channel_open(principal, "web"),
            )

    def answer_question(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: TurnId, request_id: str, answer: str,
    ) -> ClarificationReply:
        with self._control(principal, session_id) as service:
            return service.answer_question(
                principal=principal, session_id=session_id, turn_id=turn_id, request_id=request_id, answer=answer,
            )

    def decide_approval(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: TurnId, request_id: str,
        command_digest: str, decision: ApprovalDecision,
    ) -> ApprovalDecisionReceipt:
        with self._control(principal, session_id) as service:
            return service.decide_approval(
                principal=principal, session_id=session_id, turn_id=turn_id, request_id=request_id,
                command_digest=command_digest, decision=decision,
            )
