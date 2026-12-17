"""Deployment service for opening local drivers and finding active agents."""

from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, ExitStack, contextmanager
from dataclasses import dataclass

from personal_agent.application.conversation import ConversationService
from personal_agent.application.conversation.agent_events import AgentEvent, AgentExtension
from personal_agent.application.conversation.agent_registry import AgentRegistry
from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.journal import InMemoryInteractionJournal
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.session_inbox import PendingWebTurn
from personal_agent.application.delegation import ChildActivation
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, SessionId
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.subscriptions import EventSelection

from .agent_roles import AgentRoles


@dataclass(frozen=True, slots=True)
class ChildRequest:
    activation: ChildActivation
    checkpoint: Callable[[], InteractionTrace]

    def check_active(self) -> None:
        self.checkpoint()


@dataclass(frozen=True, slots=True)
class AgentFactory:
    """Published only while all root drivers and their hooks are live."""

    roots: Mapping[str, ConversationService]
    child: Callable[[AgentPreset, ChildRequest], AbstractContextManager[ConversationService]]


class Agents:
    def __init__(self, roles: AgentRoles, journal: InMemoryInteractionJournal) -> None:
        self._roles = roles
        self._journal = journal
        self._factory: AgentFactory | None = None
        self.active = AgentRegistry()

    @contextmanager
    def register_factory(self, factory: AgentFactory) -> Iterator[None]:
        """Install once during deployment, before any worker can start."""
        if self._factory is not None:
            raise RuntimeError("Agent 工厂已注册")
        if factory.roots.keys() != self._roles.roots.keys():
            raise ValueError("Agent 工厂与主预设不匹配")
        self._factory = factory
        try:
            yield
        finally:
            self._factory = None

    def _drivers(self) -> AgentFactory:
        if self._factory is None:
            raise RuntimeError("Agent 工厂已关闭或尚未注册")
        return self._factory

    @property
    def default(self) -> ConversationService:
        return self._drivers().roots[self._roles.default.id]

    def binding(self, principal: AuthenticatedPrincipal, session_id: SessionId, preset: str | None = None) -> AgentPreset:
        source = (self._journal.last_turn(principal=principal, session_id=session_id)
                  or self._journal.pending_followup(principal, session_id))
        return self._roles.root(preset, recorded=source.agent_binding if source else None)

    def root(self, principal: AuthenticatedPrincipal, session_id: SessionId,
             preset: str | None = None) -> ConversationService:
        return self._drivers().roots[self.binding(principal, session_id, preset).id]

    def resume(self, tail: InteractionTrace | None, head: PendingWebTurn | None) -> ConversationService:
        """Use the writer's existing snapshot, including its queued input if present."""
        source = tail or head
        binding = self._roles.root(recorded=source.agent_binding if source else None)
        if head is not None and head.agent_binding != binding:
            raise ConversationOperationConflict("排队输入的预设已改变")
        return self._drivers().roots[binding.id]

    @contextmanager
    def child(
        self, activation: ChildActivation, checkpoint: Callable[[], InteractionTrace],
    ) -> Iterator[ConversationService]:
        binding = activation.session.agent_preset
        if binding is None:
            raise PermissionError("本地委派缺少预设绑定")
        available = self._roles.roots if activation.profile == "local" else self._roles.children
        if available.get(binding.id) != binding:
            raise ValueError("子会话的插件或工具授权已变化")
        with self._drivers().child(binding, ChildRequest(activation, checkpoint)) as service:
            yield service

    def visible(self, scope: ExecutionScope) -> bool:
        if scope.session_id is None or scope.session_id.startswith("child_"):
            return False
        handle = self.active.get(scope)
        return handle is not None and handle.platform == "web"

    @contextmanager
    def observe(self, publish: Callable[[AgentEvent], None], *, owner: object) -> Iterator[None]:
        with ExitStack() as subscriptions:
            for service in self._drivers().roots.values():
                subscriptions.enter_context(service.agent_events.observers.bind(publish, owner=owner))
            yield

    @contextmanager
    def bind(self, extension: AgentExtension, selection: EventSelection = EventSelection()) -> Iterator[None]:
        with ExitStack() as subscriptions:
            for service in self._drivers().roots.values():
                subscriptions.enter_context(service.agent_events.bind(extension, selection=selection))
            yield
