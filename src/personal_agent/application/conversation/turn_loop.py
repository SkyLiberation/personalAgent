"""Advance one committed conversation turn until delivery or an explicit wait."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin

from .errors import ConversationTurnBlocked
from .final_delivery import FinalDelivery
from .journal import InMemoryInteractionJournal
from .agent_events import AgentEvents
from .model_calls import ModelCalls
from .model_decision import ModelDecisions
from .models import (
    ConversationTurnView,
    FinalMessage,
    InteractionTrace,
)
from .step_settlement import TurnProgress
from .turn_policy import StopTurn
from .model_actions import DecodedToolBatch


class ToolBatches(Protocol):
    def recover(self, work: TurnProgress, trace: InteractionTrace) -> None: ...

    def run(
        self, work: TurnProgress, trace: InteractionTrace, decision: DecodedToolBatch, origin: ModelToolOrigin,
    ) -> ConversationTurnView | None: ...


@dataclass(frozen=True, slots=True)
class TurnLoop:
    journal: InMemoryInteractionJournal
    calls: ModelCalls
    decisions: ModelDecisions
    delivery: FinalDelivery
    agent_events: AgentEvents
    batch: ToolBatches

    def run(self, prior: InteractionTrace) -> ConversationTurnView:
        return self.agent_events.drive(prior, lambda: self._advance(prior))

    def _advance(self, prior: InteractionTrace) -> ConversationTurnView:
        work = TurnProgress.resume(prior)
        self.batch.recover(work, prior)
        while True:
            trace = self.journal.get(work.turn_id)
            work.usage = trace.usage
            gate = self.agent_events.policy.check(trace)
            if gate != "active" and trace.has_unsettled_commands:
                raise ConversationTurnBlocked(trace.turn_id)
            if isinstance(gate, StopTurn):
                return self._stop(work, gate)
            ready = self._prepare(work, trace)
            if isinstance(ready, ConversationTurnView):
                return ready
            outcome = self._step(work, ready)
            if outcome is not None:
                return outcome

    def _stop(self, work: TurnProgress, stop: StopTurn) -> ConversationTurnView:
        if stop.feedback is not None:
            work.inputs.append(stop.feedback)
        return self.delivery.limitation(work, stop.message)

    def _prepare(self, work: TurnProgress, trace: InteractionTrace) -> InteractionTrace | ConversationTurnView:
        scope = trace.turn_scope
        trace = self.calls.recover_main(trace)
        work.usage = trace.usage
        if trace.pending_main_decision is not None:
            return trace
        stop = self.agent_events.before_claim(trace)
        if stop is not None and self.journal.pending_steering(work.turn_id):
            return self._stop(work, stop)
        if stop is None and self.delivery.pending_final_candidate(work.inputs, trace) is None:
            self.agent_events.consume_committed(trace)
        claimed = self.journal.claim_steering(scope)
        if claimed.steering != trace.steering:
            self.agent_events.claimed(claimed, len(trace.steering))
            self.agent_events.consume_committed(claimed)
        return claimed

    def _step(self, work: TurnProgress, trace: InteractionTrace) -> ConversationTurnView | None:
        work.usage = trace.usage
        if (candidate := self.delivery.pending_final_candidate(work.inputs, trace)) is not None:
            latest = self.journal.get(trace.turn_id)
            if isinstance(self.agent_events.policy.check(latest), StopTurn):
                return None
            return self.delivery.submit(work, latest, candidate)

        run_ref = trace.turn_id
        decision_trace = self.journal.get(run_ref)
        paid_main = any(not record.consumed and record.active_response_refs
            and record.operation == "agent_interaction_turn" for record in decision_trace.model_decisions)
        if not paid_main and decision_trace.pending_main_decision is None:
            if (stop := self.agent_events.pre_step(decision_trace, work.usage)) is not None:
                return self._stop(work, stop)

        decision = self.decisions.advance(work, trace)
        if decision is None or isinstance(decision, ConversationTurnView):
            return decision
        trace = self.journal.get(run_ref)
        if isinstance(self.agent_events.policy.check(trace), StopTurn):
            return None
        if isinstance(decision, FinalMessage):
            return self.delivery.submit(work, trace, decision)
        return self.batch.run(work, trace, decision.decision, decision.origin)
