"""Required, synchronous decisions at turn boundaries. Observers cannot override them."""

from dataclasses import dataclass
from typing import Literal, Protocol

from personal_agent.application.conversation.models import (
    DecisionFeedback,
    InteractionTrace,
    ToolCallProposal,
)
from personal_agent.kernel.contracts.prompt import PromptSpec


@dataclass(frozen=True, slots=True)
class StopTurn:
    message: str
    feedback: DecisionFeedback | None = None


class TurnPolicy(Protocol):
    def check(self, trace: InteractionTrace) -> Literal["active", "wrapup"] | StopTurn: ...

    def wrapup_notice(self, trace: InteractionTrace) -> PromptSpec | None: ...

    def dispatch_feedback(self, trace: InteractionTrace, action: ToolCallProposal) -> DecisionFeedback | None: ...
