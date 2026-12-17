"""One deployment's live drivers. A handle never grants access to a session."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from threading import Lock
from uuid import uuid4

from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope
from personal_agent.kernel.contracts.tool import PluginName

from .errors import ConversationTurnBlocked
from .models import InteractionTrace


@dataclass(frozen=True, slots=True)
class AgentHandle:
    scope: ExecutionScope
    activation_id: str
    preset: PluginName
    platform: str


@dataclass(slots=True)
class _Driver:
    handle: AgentHandle
    tools: str | None = None


class AgentRegistry:
    """Track one activation per turn, including while its exit hooks unwind."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._drivers: dict[ExecutionScope, _Driver] = {}
        self._initiator: ContextVar[AgentHandle | None] = ContextVar("agent_initiator", default=None)

    @contextmanager
    def enter(self, trace: InteractionTrace) -> Iterator[AgentHandle]:
        scope = trace.turn_scope
        handle = AgentHandle(scope, uuid4().hex, trace.agent_binding.id, trace.source_platform)
        with self._lock:
            if scope in self._drivers:
                raise ConversationTurnBlocked(trace.turn_id)
            self._drivers[scope] = _Driver(handle)
        token = self._initiator.set(handle)
        try:
            yield handle
        finally:
            self._initiator.reset(token)
            with self._lock:
                del self._drivers[scope]

    def get(self, scope: ExecutionScope) -> AgentHandle | None:
        if scope.session_id is None or scope.turn_id is None:
            return None
        turn = ExecutionScope(principal=scope.principal, session_id=scope.session_id, turn_id=scope.turn_id)
        with self._lock:
            driver = self._drivers.get(turn)
            return driver.handle if driver is not None else None

    def list(self, principal: AuthenticatedPrincipal) -> tuple[AgentHandle, ...]:
        with self._lock:
            return tuple(driver.handle for scope, driver in self._drivers.items() if scope.principal == principal)

    def current_initiator(self) -> AgentHandle | None:
        # A copied context may outlive the activation or see the same turn resume.
        handle = self._initiator.get()
        return handle if handle is not None and self.get(handle.scope) is handle else None

    def catalog_changed(self, scope: ExecutionScope, tools: str) -> bool:
        with self._lock:
            driver = self._drivers.get(scope)
            if driver is None or driver.tools == tools:
                return False
            driver.tools = tools
            return True
