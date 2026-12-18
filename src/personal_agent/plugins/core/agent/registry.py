"""Live Agent identities for one published factory. Only the writer can enter."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from threading import Lock
from uuid import uuid4

from personal_agent.application.conversation.errors import ConversationTurnBlocked
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
    SessionId,
)
from personal_agent.plugins.core.session_store.store import SessionStore

from .identity import AgentHandle, AgentStart


@dataclass(slots=True)
class _Entry:
    agent: AgentHandle
    tools: str | None = None


class AgentRegistry:
    def __init__(self, sessions: SessionStore) -> None:
        self._sessions = sessions
        self._lock = Lock()
        self._entries: dict[tuple[AuthenticatedPrincipal, SessionId], _Entry] = {}
        self._initiator: ContextVar[AgentHandle | None] = ContextVar("agent_initiator", default=None)
        self._closed = False

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._entries.clear()

    @contextmanager
    def enter(
        self, trace: InteractionTrace, source: AgentStart, *, disposed: Callable[[AgentHandle], None],
    ) -> Iterator[AgentHandle]:
        key = trace.principal, trace.session_id
        session = self._sessions.current(*key)
        agent = AgentHandle(session, trace.turn_id, uuid4().hex, source, trace.agent_binding.id, trace.source_platform)
        entry = _Entry(agent)
        with self._lock:
            if self._closed:
                raise RuntimeError("Agent 工厂已关闭")
            if key in self._entries:
                raise ConversationTurnBlocked(trace.turn_id)
            self._entries[key] = entry
        token = self._initiator.set(agent)
        try:
            yield agent
        finally:
            try:
                with self._lock:
                    if self._entries.get(key) is entry:
                        del self._entries[key]
                # Hide both this agent and any outer initiator while observers run.
                disposed(agent)
            finally:
                self._initiator.reset(token)

    def get(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> AgentHandle | None:
        with self._lock:
            entry = self._entries.get((principal, session_id))
            return entry.agent if entry else None

    def list(self, principal: AuthenticatedPrincipal) -> tuple[AgentHandle, ...]:
        with self._lock:
            return tuple(entry.agent for (owner, _), entry in self._entries.items() if owner == principal)

    def live(self, agent: AgentHandle) -> bool:
        return self.get(agent.session.principal, agent.session.session_id) is agent

    def current_initiator(self) -> AgentHandle | None:
        agent = self._initiator.get()
        return agent if agent is not None and self.live(agent) else None

    def require_initiator(self, scope: ExecutionScope) -> AgentHandle:
        agent = self.current_initiator()
        if agent is None or not agent.matches(scope):
            raise RuntimeError("Agent 事件缺少匹配的活跃发起方")
        return agent

    def catalog_changed(self, agent: AgentHandle, tools: str) -> bool:
        with self._lock:
            entry = self._entries.get((agent.session.principal, agent.session.session_id))
            if entry is None or entry.agent is not agent or entry.tools == tools:
                return False
            entry.tools = tools
            return True
