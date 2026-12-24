"""Team and plugin deliveries belong to their recipient's log."""

from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.injected_context import (
    TEAM_PRODUCER,
    ContextDelivery,
    InjectedContext,
)
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.kernel.contracts.scope import TurnId

from .events import Frame, Injection, SessionView


def submit(view: SessionView, frame: Frame, fact: InjectedContext, *, closed: bool) -> ContextDelivery:
    previous = view.contexts.get((fact.producer, fact.event_id))
    if previous:
        if previous.fact != fact:
            raise ConversationOperationConflict("插件事件标识已绑定不同内容或范围")
        return previous.delivery
    delivery = ContextDelivery(
        producer=fact.producer,
        event_id=fact.event_id,
        outcome="undelivered" if closed else "queued",
        reason="target_closed" if closed else None,
    )
    frame.contexts.append(Injection(fact=fact, delivery=delivery))
    return delivery


def queued(view: SessionView, turn_id: TurnId, *, targeted: bool, general: bool) -> tuple[InjectedContext, ...]:
    return tuple(
        e.fact
        for e in view.contexts.values()
        if e.delivery.outcome == "queued"
        and (targeted or e.fact.producer == TEAM_PRODUCER)
        and (e.fact.target_turn_id == turn_id or (general and e.fact.target_turn_id is None))
    )


def bind(
    view: SessionView, frame: Frame, trace: InteractionTrace, step: int, facts: tuple[InjectedContext, ...]
) -> None:
    consumed = set()
    for fact in facts:
        key = fact.producer, fact.event_id
        entry = view.contexts.get(key)
        if not entry or entry.fact != fact or entry.delivery.outcome != "queued" or key in consumed:
            raise ConversationOperationConflict("插件事实已接入或超出当前轮次范围")
        consumed.add(key)
        delivery = entry.delivery.model_copy(update={"outcome": "bound", "turn_id": trace.turn_id, "step_no": step})
        frame.contexts.append(Injection(fact=fact, delivery=delivery))
    if trace.final_message is not None:
        for key, entry in view.contexts.items():
            if (
                key not in consumed
                and entry.fact.target_turn_id == trace.turn_id
                and entry.delivery.outcome == "queued"
            ):
                delivery = entry.delivery.model_copy(update={"outcome": "undelivered", "reason": "target_closed"})
                frame.contexts.append(Injection(fact=entry.fact, delivery=delivery))
