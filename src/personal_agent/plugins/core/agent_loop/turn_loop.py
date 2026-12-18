"""Advance one committed conversation turn until delivery or an explicit wait."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from personal_agent.application.conversation.errors import ConversationTurnBlocked
from personal_agent.application.conversation.final_delivery import FinalDelivery
from personal_agent.application.conversation.model_actions import DecodedToolBatch
from personal_agent.application.conversation.models import (
    ConversationTurnView,
    FinalMessage,
    InteractionTrace,
)
from personal_agent.application.conversation.ports import ConversationRevisionStore
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.plugins.core.agent.events import AgentEvents
from personal_agent.plugins.core.session_data.operations import (
    SessionInputs,
    claim_steering,
)

from .model_calls import ModelCalls
from .model_decision import ModelDecisions
from .step_settlement import TurnProgress
from .turn_policy import StopTurn, TurnPolicy


class ToolBatches(Protocol):
    def recover(self, work: TurnProgress, trace: InteractionTrace) -> None: ...

    def run(
        self, work: TurnProgress, trace: InteractionTrace, decision: DecodedToolBatch, origin: ModelToolOrigin,
    ) -> ConversationTurnView | None: ...


@dataclass(frozen=True, slots=True)
class TurnLoop:
    journal: ConversationRevisionStore
    inputs: SessionInputs
    calls: ModelCalls
    decisions: ModelDecisions
    delivery: FinalDelivery
    agent_events: AgentEvents
    policy: TurnPolicy
    batch: ToolBatches

    def run(self, prior: InteractionTrace) -> ConversationTurnView:
        work = TurnProgress.resume(prior)
        self.batch.recover(work, prior)
        while True:
            ready = self._pre_step(work)
            if isinstance(ready, StopTurn):
                if ready.feedback is not None:
                    work.inputs.append(ready.feedback)
                return self.delivery.limitation(work, ready.message)
            outcome = self._step(work, ready)
            if outcome is not None:
                return outcome

    def _pre_step(self, work: TurnProgress) -> InteractionTrace | FinalMessage | StopTurn:
        """Choose exactly one path: stop, retry a saved answer, or enter the model step."""
        trace = self.journal.get(work.turn_id)
        work.usage = trace.usage
        gate = self.policy.check(trace)
        if gate != "active" and trace.has_unsettled_commands:
            raise ConversationTurnBlocked(trace.turn_id)
        if isinstance(gate, StopTurn):
            return gate

        trace = self.calls.recover_main(trace)
        work.usage = trace.usage
        if trace.pending_main_decision is None:
            claimed = self._claim(work, trace)
            if isinstance(claimed, StopTurn):
                return claimed
            trace = claimed
            work.usage = trace.usage

        candidate = self.delivery.pending_final_candidate(work.inputs, trace)
        if candidate is not None:
            return candidate
        # A committed extension can change the revision. Admit against the latest facts.
        stop = self._admit_step(self.journal.get(work.turn_id), work)
        return stop if stop is not None else trace

    def _claim(self, work: TurnProgress, trace: InteractionTrace) -> InteractionTrace | StopTurn:
        stop = self.calls.resources.pre_step(trace, trace.usage, claiming=True)
        if stop is not None and self.inputs.pending_steering(work.turn_id):
            return stop
        if stop is None and self.delivery.pending_final_candidate(work.inputs, trace) is None:
            self.agent_events.consume_committed(trace)
        claimed = claim_steering(trace.turn_scope, self.inputs, self.journal)
        if claimed.steering != trace.steering:
            self.agent_events.claimed(claimed, len(trace.steering))
            self.agent_events.consume_committed(claimed)
        return claimed

    def _admit_step(self, trace: InteractionTrace, work: TurnProgress) -> StopTurn | None:
        # Resume a reserved request or settle a paid response without proposing another step.
        if trace.pending_main_decision is not None or any(
            record.operation == "agent_interaction_turn" and not record.consumed and record.active_response_refs
            for record in trace.model_decisions
        ):
            return None
        if (stop := self.calls.resources.pre_step(trace, work.usage)) is not None:
            return stop
        proposal = self.agent_events.propose_step(trace)
        if isinstance(result := self.policy.check(trace), StopTurn):
            return result
        if self.agent_events.step_blocked(proposal):
            raise ConversationTurnBlocked(trace.turn_id)
        return None

    def _step(self, work: TurnProgress, ready: InteractionTrace | FinalMessage) -> ConversationTurnView | None:
        decision = ready if isinstance(ready, FinalMessage) else self.decisions.advance(work, ready)
        if decision is None or isinstance(decision, ConversationTurnView):
            return decision
        trace = self.journal.get(work.turn_id)
        if isinstance(self.policy.check(trace), StopTurn):
            return None
        if isinstance(decision, FinalMessage):
            return self.delivery.submit(work, trace, decision)
        return self.batch.run(work, trace, decision.decision, decision.origin)
