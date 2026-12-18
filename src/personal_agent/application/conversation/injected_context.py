"""Typed data added by a registered producer at a Conversation step."""

from typing import Annotated, Literal, TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field

from personal_agent.kernel.contracts.scope import TurnId

from .errors import ConversationOperationConflict

if TYPE_CHECKING:
    from .models import InteractionTrace


ProducerId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,99}$")]


class ContextFact(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event_id: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=4_000)
    target_turn_id: TurnId | None = None


TEAM_PRODUCER = "agent_team"


class InjectedContext(ContextFact):
    producer: ProducerId
    # Team payload includes a runtime-authored sender envelope around up to 8000 characters.
    text: str = Field(min_length=1, max_length=12_000)

    def applies_to(self, trace: "InteractionTrace") -> bool:
        if self.producer == TEAM_PRODUCER:
            return self.target_turn_id == trace.turn_id and trace.final_message is None
        return eligible(trace, self.target_turn_id)


class ContextDelivery(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    producer: ProducerId
    event_id: str
    outcome: Literal["queued", "bound", "undelivered"]
    turn_id: TurnId | None = None
    step_no: int | None = None
    reason: str | None = None


def eligible(trace: "InteractionTrace", target_turn_id: TurnId | None) -> bool:
    return (trace.source_platform == "web" and trace.job_result is None and trace.final_message is None
            and (target_turn_id == trace.turn_id if target_turn_id is not None
                 else trace.goal_round is None and trace.messages[-1].role == "user"))


def new_step_facts(trace: "InteractionTrace", previous: "InteractionTrace | None") -> tuple[int, tuple[InjectedContext, ...]]:
    from .models import ActionObservation

    before = previous.inputs if previous is not None else ()
    prior = tuple(item for item in before if isinstance(item, ActionObservation) and item.injected_context is not None)
    facts = tuple(item for item in trace.inputs if isinstance(item, ActionObservation) and item.injected_context is not None)
    if facts[:len(prior)] != prior:
        raise ConversationOperationConflict("已接入的插件事实不可改写")
    if facts == prior:
        return 0, ()
    prior_decisions = previous.model_decisions if previous is not None else ()
    step = trace.model_decisions[-1] if len(trace.model_decisions) == len(prior_decisions) + 1 else None
    if (step is None or step.step_no is None or step.status != "pending" or step.input_start != len(trace.inputs)
            or trace.model_decisions[:-1] != prior_decisions or trace.inputs[:len(before)] != before):
        raise ConversationOperationConflict("插件事实须随新模型请求接入")
    added = tuple(item.injected_context for item in facts[len(prior):])
    if any(not item.applies_to(trace) for item in added):
        raise ConversationOperationConflict("插件事实超出当前轮次范围")
    return step.step_no, added
