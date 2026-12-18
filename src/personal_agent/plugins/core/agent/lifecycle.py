"""Bind a live Agent to one turn advancement, including its activation and exit hooks."""

from collections.abc import Callable
from contextlib import ExitStack
from functools import partial

from personal_agent.application.conversation.errors import (
    ConversationSteeringPending,
    ConversationTurnBlocked,
    ConversationTurnPending,
)
from personal_agent.application.conversation.models import (
    ConversationTurnView,
    InteractionTrace,
)
from personal_agent.capabilities.contracts.model import (
    ModelActionDefinition,
    ModelDelta,
    StreamChunk,
    StreamConsumer,
)
from personal_agent.capabilities.events import CapabilityEvents, ToolCatalog
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.subscriptions import Bindings, notify

from .events import (
    AgentCreated,
    AgentDisposed,
    AgentError,
    AgentEvent,
    AgentEvents,
    AgentStatus,
    AssistantStream,
)
from .identity import AgentHandle, AgentStart, RunAgent
from .registry import AgentRegistry

AdvanceTurn = Callable[[InteractionTrace], ConversationTurnView]


class AgentLifecycle:
    """Root presets share observers. A child has its own observers and the same live registry."""

    def __init__(self, registry: AgentRegistry) -> None:
        self._registry = registry
        self.observers = Bindings[Callable[[AgentEvent], None]]()

    def emit(self, event: AgentEvent) -> None:
        notify(self.observers, event)

    def require_initiator(self, scope: ExecutionScope) -> AgentHandle:
        return self._registry.require_initiator(scope)

    def _disposed(self, agent: AgentHandle) -> None:
        self.emit(AgentDisposed(agent))

    def bind(self, events: AgentEvents, advance: AdvanceTurn) -> RunAgent:
        return partial(self._drive, events, advance)

    def _drive(
        self, events: AgentEvents, advance: AdvanceTurn, trace: InteractionTrace, source: AgentStart,
    ) -> ConversationTurnView:
        with self._registry.enter(trace, source, disposed=self._disposed) as agent:
            created = AgentCreated(agent)
            try:
                self.emit(created)
                with ExitStack() as resources:
                    events.activate(created, resources)
                    self.emit(AgentStatus(agent, "running"))
                    view = advance(trace)
            except ConversationSteeringPending:
                self.emit(AgentStatus(agent, "steered"))
                raise
            except ConversationTurnPending:
                self.emit(AgentStatus(agent, "pending"))
                raise
            except ConversationTurnBlocked:
                self.emit(AgentStatus(agent, "blocked"))
                raise
            except Exception as exc:
                self.emit(AgentError(agent, type(exc).__name__))
                self.emit(AgentStatus(agent, "error"))
                raise
            else:
                self.emit(AgentStatus(agent, view.disposition))
            return view

    def model_stream(
        self, scope: ExecutionScope, invocation_id: str, definitions: tuple[ModelActionDefinition, ...],
        events: CapabilityEvents,
    ) -> StreamConsumer | None:
        initiator = self._registry.current_initiator()
        if initiator is None or not initiator.matches(scope):
            return None
        tools = [item.model_dump(mode="json") for item in definitions if item.kind == "tool"]
        if self._registry.catalog_changed(initiator, canonical_digest(tools)):
            events.changed(ToolCatalog(scope, invocation_id, len(tools)))
        if not self.observers:
            return None
        announced: set[str] = set()

        def received(chunk: StreamChunk) -> None:
            if not isinstance(chunk, ModelDelta) or not chunk.meaningful or chunk.attempt_id in announced:
                return
            if not self._registry.live(initiator):
                return
            announced.add(chunk.attempt_id)
            self.emit(AssistantStream(initiator, invocation_id, chunk.attempt_id, chunk.ordinal))
        return received
