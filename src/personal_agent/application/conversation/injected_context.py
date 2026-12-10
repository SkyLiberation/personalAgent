"""Typed data added by a registered producer at a Conversation step."""

from typing import Annotated, Literal, TYPE_CHECKING
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

from personal_agent.kernel.contracts.scope import TurnId
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId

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


@dataclass(frozen=True, slots=True)
class _MemoryFact:
    digest: str
    pending: InjectedContext | None
    delivery: ContextDelivery


class MemoryContextInbox:
    def __init__(self) -> None:
        self._facts: dict[tuple[AuthenticatedPrincipal, SessionId, str, str], _MemoryFact] = {}

    def submit(self, principal: AuthenticatedPrincipal, session_id: SessionId, fact: InjectedContext,
               *, closed: bool) -> ContextDelivery:
        key = principal, session_id, fact.producer, fact.event_id
        existing = self._facts.get(key)
        digest = canonical_digest(fact)
        if existing is not None:
            if existing.digest != digest:
                raise ConversationOperationConflict("插件事件标识已绑定不同内容或范围")
            return existing.delivery
        receipt = ContextDelivery(producer=fact.producer, event_id=fact.event_id,
            outcome="undelivered" if closed else "queued", reason="target_closed" if closed else None)
        self._facts[key] = _MemoryFact(digest, None if closed else fact, receipt)
        return receipt

    def pending(self, trace: "InteractionTrace") -> tuple[InjectedContext, ...]:
        return tuple(item.pending for key, item in self._facts.items()
                     if key[:2] == (trace.principal, trace.session_id) and item.pending is not None
                     and item.pending.applies_to(trace))[:16]

    def changes(self, trace: "InteractionTrace", previous: "InteractionTrace | None"):
        step, facts = new_step_facts(trace, previous)
        updates = {}
        for fact in facts:
            key = trace.principal, trace.session_id, fact.producer, fact.event_id
            row = self._facts.get(key)
            if row is None or row.pending != fact or key in updates:
                raise ConversationOperationConflict("插件事实已接入或超出当前轮次范围")
            updates[key] = _MemoryFact(row.digest, None, row.delivery.model_copy(
                update={"outcome": "bound", "turn_id": trace.turn_id, "step_no": step}))
        if trace.final_message is not None:
            for key, row in self._facts.items():
                if row.pending is not None and row.pending.target_turn_id == trace.turn_id:
                    updates[key] = _MemoryFact(row.digest, None, row.delivery.model_copy(
                        update={"outcome": "undelivered", "reason": "target_closed"}))
        return updates

    def commit(self, updates) -> None:
        self._facts.update(updates)
