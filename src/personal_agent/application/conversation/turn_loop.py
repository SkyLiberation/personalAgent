"""Advance one committed conversation turn until delivery or an explicit wait."""

from __future__ import annotations

from dataclasses import dataclass

from personal_agent.kernel.prompt_registry import PromptCatalog

from .budget import ConversationBudget, deadline_elapsed
from .errors import ConversationTurnBlocked
from .final_delivery import FinalDelivery
from .journal import InMemoryInteractionJournal
from .agent_events import AgentEvents
from .model_calls import ModelCalls
from .model_decision import ModelDecisions
from .models import (
    ConversationTurnView,
    DecisionFeedback,
    FinalMessage,
    InteractionTrace,
)
from .step_settlement import TurnProgress
from .todo import TodoSnapshot
from .tool_batch import ToolBatch


@dataclass(frozen=True, slots=True)
class TurnLoop:
    journal: InMemoryInteractionJournal
    prompts: PromptCatalog
    budget: ConversationBudget
    calls: ModelCalls
    decisions: ModelDecisions
    delivery: FinalDelivery
    agent_events: AgentEvents
    batch: ToolBatch

    def run(self, prior: InteractionTrace, todo: TodoSnapshot | None) -> ConversationTurnView:
        return self.agent_events.drive(prior, lambda: self._advance(prior, todo))

    def _advance(self, prior: InteractionTrace, todo: TodoSnapshot | None) -> ConversationTurnView:
        work = TurnProgress.resume(prior, todo)
        self.batch.recover(work, prior)
        while True:
            trace = self.journal.get(work.turn_id)
            work.usage = trace.usage
            gate = self.agent_events.goal(trace)
            if gate != "active" and trace.has_unsettled_commands:
                raise ConversationTurnBlocked(trace.turn_id)
            if gate == "superseded":
                return self._superseded(work, trace)
            ready = self._prepare(work, trace)
            if isinstance(ready, ConversationTurnView):
                return ready
            outcome = self._step(work, ready)
            if outcome is not None:
                return outcome

    def _superseded(self, work: TurnProgress, trace: InteractionTrace) -> ConversationTurnView:
        message = self.prompts.get("conversation.goal.round_superseded").template
        pending = next((record for record in reversed(trace.responded_steps) if not record.consumed), None)
        if pending is not None and pending.assistant is not None and pending.assistant.call_ids:
            work.inputs.append(DecisionFeedback(action_id="goal_round", reason_code="goal_round_superseded",
                                           message=message, disposition="fail_closed"))
        return self.delivery.limitation(work, message)

    def _prepare(self, work: TurnProgress, trace: InteractionTrace) -> InteractionTrace | ConversationTurnView:
        scope = trace.turn_scope
        trace = self.calls.recover_main(trace)
        work.usage = trace.usage
        if trace.pending_main_decision is not None:
            return trace
        exhausted = deadline_elapsed(trace.run_deadline_at) or self.budget.new_decision_exhausted(trace, trace.usage)
        if self.journal.pending_steering(work.turn_id) and exhausted:
            return self.delivery.budget_exhausted(work)
        if not exhausted and self.delivery.pending_final_candidate(work.inputs, trace) is None:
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
            if self.agent_events.goal(latest) == "superseded":
                return None
            return self.delivery.submit(work, latest, candidate)

        run_ref = trace.turn_id
        decision_trace = self.journal.get(run_ref)
        paid_main = any(not record.consumed and record.active_response_refs
            and record.operation == "agent_interaction_turn" for record in decision_trace.model_decisions)
        if not paid_main and decision_trace.pending_main_decision is None:
            if deadline_elapsed(trace.run_deadline_at):
                return self.delivery.limitation(work, self.prompts.render("conversation.service.run_deadline_limitation"))
            if self.budget.new_decision_exhausted(decision_trace, work.usage):
                return self.delivery.budget_exhausted(work)

            if not self.agent_events.pre_step(decision_trace):
                return self._superseded(work, decision_trace)

        decision = self.decisions.advance(work, trace)
        if decision is None or isinstance(decision, ConversationTurnView):
            return decision
        trace = self.journal.get(run_ref)
        if self.agent_events.goal(trace) == "superseded":
            return None
        if isinstance(decision, FinalMessage):
            return self.delivery.submit(work, trace, decision)
        return self.batch.run(work, trace, decision.decision, decision.origin)
