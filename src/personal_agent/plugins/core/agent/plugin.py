"""Deployment service for opening local drivers and finding active agents."""

from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from functools import partial
from threading import Lock
from types import MappingProxyType

from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.observation.lifecycle_reader import (
    LifecycleReader,
    LifecycleSource,
)
from personal_agent.application.conversation.service import ConversationService
from personal_agent.application.conversation.session_events import SessionConsumer
from personal_agent.capabilities.events import CapabilityEvent, CapabilityEvents
from personal_agent.application.conversation.errors import ConversationOperationNotFound
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.subscriptions import EventSelection
from personal_agent.orchestration.agent_roles import AgentRoles
from personal_agent.orchestration.plugin_api import Plugin, SessionContributions
from personal_agent.orchestration.session_host import SessionHost
from personal_agent.plugins.core.session_data.journal import (
    ReadonlySessionData,
    SessionSnapshot,
)
from personal_agent.plugins.core.session_store.store import SessionStore
from personal_agent.plugins.core.tools.plugin import BindToolAccess

from .events import AgentEvent, AgentEvents, AgentExtension
from .identity import AgentHandle
from .lifecycle import AgentLifecycle
from .projections import REVISIONS, TURN_HEADS, AgentTurns
from .registry import AgentRegistry


@dataclass(frozen=True, slots=True)
class ChildRequest:
    """Construction inputs scoped to one invocation of the local driver."""

    parent: ParentTaskBinding
    bind_access: BindToolAccess
    specialize: Callable[[SessionContributions], SessionContributions] | None
    checkpoint: Callable[[], InteractionTrace]

    def check_active(self) -> None:
        self.checkpoint()


@dataclass(frozen=True, slots=True)
class AgentDriver:
    """One constructed driver and the preset extensions installed for its lifetime."""

    service: ConversationService
    events: AgentEvents
    extensions: tuple[AgentExtension, ...]


@dataclass(frozen=True, slots=True)
class DriverSetup:
    """The Agent plugin owns driver installation. The loop supplies construction only."""

    binding: AgentPreset
    lifecycle: AgentLifecycle
    child: ChildRequest | None = None

    @contextmanager
    def install(self, build: "AgentFactory") -> Iterator[AgentDriver]:
        driver = build(self)
        with ExitStack() as subscriptions:
            for extension in driver.extensions:
                subscriptions.enter_context(driver.events.bind(extension))
            yield driver


AgentFactory = Callable[[DriverSetup], AgentDriver]
LiveEvent = AgentEvent | CapabilityEvent


@dataclass(frozen=True, slots=True)
class _Deployment:
    build: AgentFactory
    roots: Mapping[str, AgentDriver]
    registry: AgentRegistry
    lifecycle: AgentLifecycle


class Agents:
    def __init__(
        self, roles: AgentRoles, journal: ReadonlySessionData, sessions: SessionStore, events: CapabilityEvents,
    ) -> None:
        self._roles = roles
        self._journal = journal
        self._registration = Lock()
        self._deployment: _Deployment | None = None
        self._sessions = sessions
        self._capabilities = events

    @contextmanager
    def register_factory(self, build: AgentFactory) -> Iterator[None]:
        """Reserve before calling plugin code. Publish only after all root hooks are live."""
        if not self._registration.acquire(blocking=False):
            raise RuntimeError("Agent 工厂已注册")
        try:
            with ExitStack() as lifetime:
                registry = AgentRegistry(self._sessions)
                lifecycle = AgentLifecycle(registry)
                try:
                    roots = {
                        name: lifetime.enter_context(DriverSetup(binding, lifecycle).install(build))
                        for name, binding in self._roles.roots.items()
                    }
                    self._deployment = _Deployment(build, MappingProxyType(roots), registry, lifecycle)
                    yield
                finally:
                    self._deployment = None
                    registry.close()
        finally:
            self._registration.release()

    def _drivers(self) -> _Deployment:
        deployment = self._deployment
        if deployment is None:
            raise RuntimeError("Agent 工厂已关闭或尚未注册")
        return deployment

    @property
    def default(self) -> ConversationService:
        return self._drivers().roots[self._roles.default.id].service

    def binding(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> AgentPreset:
        snapshot = self._journal.open(principal, session_id)
        if snapshot.header is None:
            raise ConversationOperationNotFound("会话不存在")
        return self._roles.root(recorded=snapshot.header.agent_preset)

    def root(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> ConversationService:
        return self._drivers().roots[self.binding(principal, session_id).id].service

    def resume(self, snapshot: SessionSnapshot) -> ConversationService:
        """Use the writer's existing snapshot, including its queued input if present."""
        binding = self._roles.root(recorded=snapshot.binding)
        if snapshot.head is not None and snapshot.head.agent_binding != binding:
            raise ConversationOperationConflict("排队输入的预设已改变")
        return self._drivers().roots[binding.id].service

    @contextmanager
    def child(
        self, binding: AgentPreset, request: ChildRequest,
    ) -> Iterator[ConversationService]:
        if binding not in (self._roles.roots.get(binding.id), self._roles.children.get(binding.id)):
            raise ValueError("子会话的插件或工具授权已变化")
        deployment = self._drivers()
        setup = DriverSetup(binding, AgentLifecycle(deployment.registry), request)
        with setup.install(deployment.build) as driver:
            yield driver.service

    def get(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> AgentHandle | None:
        return self._drivers().registry.get(principal, session_id)

    def list(self, principal: AuthenticatedPrincipal) -> tuple[AgentHandle, ...]:
        return self._drivers().registry.list(principal)

    def current_initiator(self) -> AgentHandle | None:
        return self._drivers().registry.current_initiator()

    @contextmanager
    def observe_web(
        self, principal: AuthenticatedPrincipal, publish: Callable[[LiveEvent], None], *,
        owner: object, selection: EventSelection,
    ) -> Iterator[None]:
        """Retain the Agent event's original subject even after detach. Capabilities carry only scope."""
        deployment = self._drivers()

        def receive(event: LiveEvent) -> None:
            scope = event.scope
            if (scope.principal != principal or scope.session_id is None or scope.session_id.startswith("child_")
                    or not selection.includes(scope, event.type)):
                return
            if isinstance(event, CapabilityEvent):
                agent = deployment.registry.get(principal, scope.session_id)
                if agent is None or not agent.matches(scope):
                    return
            else:
                agent = event.agent
            if agent.platform == "web":
                publish(event)

        with (deployment.lifecycle.observers.bind(receive, owner=owner),
              self._capabilities.observers.bind(receive, owner=owner)):
            yield

    @contextmanager
    def bind(self, extension: AgentExtension, selection: EventSelection = EventSelection()) -> Iterator[None]:
        with ExitStack() as subscriptions:
            for driver in self._drivers().roots.values():
                subscriptions.enter_context(driver.events.bind(extension, selection=selection))
            yield


class AgentHistory:
    """Create an independently authorized lifecycle cursor for each subscriber group."""

    def __init__(self, lifecycle: LifecycleSource, prompts: PromptCatalog, host: SessionHost, turns: AgentTurns) -> None:
        self._lifecycle = lifecycle
        self._prompts = prompts
        self._authorize = host.preflight_web
        self._turns = turns

    @contextmanager
    def reader(
        self, principal: AuthenticatedPrincipal, consumers: tuple[SessionConsumer, ...], *, selection: EventSelection,
    ) -> Iterator[LifecycleReader]:
        authorize = partial(self._authorize, principal)
        authorize()
        reader = LifecycleReader(
            self._lifecycle, principal, consumers=consumers, prompts=self._prompts,
            authorize=authorize, selection=selection, select=self._turns.lifecycle,
        )
        try:
            yield reader
        finally:
            reader.close()


PLUGIN = Plugin(host_services=(Agents, AgentTurns, AgentHistory), session_projections=(TURN_HEADS, REVISIONS))
