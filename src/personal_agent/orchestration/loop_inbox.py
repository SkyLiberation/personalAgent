"""Accept and inspect loop inputs without taking the session writer lock."""

from collections.abc import Callable

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.errors import ConversationInputError, ConversationOperationNotFound
from personal_agent.application.conversation.injected_context import (
    TEAM_PRODUCER, ContextDelivery, ContextFact, InjectedContext, ProducerId,
)
from personal_agent.application.conversation.plan_mode import PlanModeCommand, PlanModeSelection
from personal_agent.application.conversation.session_goal import SessionGoalService, is_goal_command
from personal_agent.application.conversation.session_inbox import FollowupInput, SessionInput, SessionInputReceipt
from personal_agent.infra.storage.sqlite_conversation_journal import SqliteInteractionJournal
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId

from .agent_plugin import Agents
from .conversation_controls import supports_plan
from .session_host import SessionHost


class LoopInbox:
    def __init__(
        self, journal: SqliteInteractionJournal, agents: Agents, artifacts: ArtifactService,
        goals: SessionGoalService | None, host: SessionHost,
    ) -> None:
        self._journal = journal
        self._agents = agents
        self._artifacts = artifacts
        self._goals = goals
        self._host = host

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
            return self._journal.inject_context(
                principal, session_id, InjectedContext(producer=producer, **fact.model_dump()),
                goal_session_exists=self._has_goal(principal, session_id),
            )

        return inject

    def submit(self, principal: AuthenticatedPrincipal, session_id: SessionId, item: SessionInput) -> SessionInputReceipt:
        self._host.authorize_web(principal)
        receipt = self._enqueue(principal, session_id, item)
        if receipt.state == "queued":
            self._host.wake(principal, session_id)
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
        existing = self._journal.session_input(principal, session_id, item.client_request_id, replay=item)
        if existing is not None:
            return existing
        if is_goal_command(item.text):
            raise ConversationInputError("请通过会话 Goal 入口提交命令")
        if isinstance(item, FollowupInput):
            self.check_attachments(principal, item.input_artifact_refs)
        binding = self._agents.binding(principal, session_id, item.preset if isinstance(item, FollowupInput) else None)
        if isinstance(item, FollowupInput) and item.plan_mode and not supports_plan(binding):
            raise ConversationInputError("当前预设不支持计划审阅")
        return self._journal.submit_session_input(principal, session_id, item, binding=binding,
            goal_session_exists=self._has_goal(principal, session_id))

    def set_plan_mode(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                      command: PlanModeCommand) -> PlanModeSelection:
        if not self._host.entry_allowed(principal, "web"):
            raise PermissionError("当前身份无法操作 Web 会话规划")
        if not supports_plan(self._agents.binding(principal, session_id)):
            raise ConversationInputError("当前预设不支持计划审阅")
        return self._journal.request_plan_mode(principal, session_id, command)

    def inputs(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, *, after: int, limit: int,
    ) -> tuple[SessionInputReceipt, ...]:
        self._host.preflight_web(principal)
        return self._journal.session_inputs(principal, session_id, after=after, limit=limit,
            goal_session_exists=self._has_goal(principal, session_id))

    def receipt(self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str) -> SessionInputReceipt:
        self._host.preflight_web(principal)
        item = self._journal.session_input(principal, session_id, request_id)
        if item is None:
            raise ConversationOperationNotFound("输入不存在")
        return item

    def withdraw(self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str) -> SessionInputReceipt:
        self._host.authorize_web(principal)
        receipt = self._journal.withdraw_session_input(principal, session_id, request_id)
        self._host.wake(principal, session_id)
        return receipt
