"""Read-only identity shared by the registry, loop entry and Agent notifications."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from personal_agent.application.conversation.models import (
    ConversationTurnView,
    InteractionTrace,
)
from personal_agent.kernel.contracts.scope import ExecutionScope, TurnId
from personal_agent.kernel.contracts.tool import PluginName
from personal_agent.plugins.core.session_store.store import SessionRef

AgentStart = Literal["create", "resume"]
RunAgent = Callable[[InteractionTrace, AgentStart], ConversationTurnView]


@dataclass(frozen=True, slots=True, eq=False)
class AgentHandle:
    """Identity of one advancement. The session reference carries no writer privileges."""

    session: SessionRef
    turn_id: TurnId
    activation_id: str
    source: AgentStart
    preset: PluginName
    platform: str

    @property
    def scope(self) -> ExecutionScope:
        return ExecutionScope(principal=self.session.principal, session_id=self.session.session_id, turn_id=self.turn_id)

    def matches(self, scope: ExecutionScope) -> bool:
        return (self.session.principal == scope.principal and self.session.session_id == scope.session_id
                and self.turn_id == scope.turn_id)
