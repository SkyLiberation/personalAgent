"""Validate final candidates and restore user-visible turn outcomes."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial

from personal_agent.application.artifacts.models import ArtifactResourceItem
from personal_agent.kernel.contracts.answer_result import ConversationAnswerSegment
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.kernel.prompt_registry import PromptCatalog

from personal_agent.plugins.core.agent.events import AgentEvents
from .artifact_sources import delivery_resource_items
from personal_agent.plugins.core.session_data.deferred_journal import DeferredConversationJournal
from .deferred_results import (
    DEFERRED_CLOSED_TEXT,
    WAITING_TEXT,
    result_owner,
)
from .deferred_runtime import parent_task
from .delivery_policy import DeliveryPolicy
from .errors import ConversationDeferredPending
from .interaction_views import PendingInteraction, pending_interaction
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData
from .models import (
    ActionObservation,
    ConversationMessage,
    ConversationTurnView,
    DecisionFeedback,
    FinalMessage,
    InteractionInput,
    InteractionTrace,
    SubmittedFinal,
    ToolCallInterval,
)
from .plan_mode import direct_user_task
from .ports import InteractionArtifactPort
from personal_agent.plugins.core.session_data.operations import SessionInputs
from personal_agent.plugins.core.agent_loop.step_settlement import StepSettlement, TurnProgress
from .todo_tools import todo_for_turn
from .workspace_changes import WORKSPACE_RECEIPT_TEXT


@dataclass(frozen=True, slots=True)
class FinalDelivery:
    agent_events: AgentEvents
    journal: ReadonlySessionData
    inputs: SessionInputs
    deliveries: DeferredConversationJournal
    settlement: StepSettlement
    policy: DeliveryPolicy
    prompts: PromptCatalog
    artifact_port: InteractionArtifactPort | None

    def recorded_turn_view(
        self, prior: InteractionTrace,
        *, validate_delivery: bool = True,
    ) -> ConversationTurnView | None:
        session_id, run_ref = prior.session_id, prior.turn_id
        todo = todo_for_turn(prior, self.journal)
        if (request := pending_interaction(prior)) is not None:
            return self.interaction_view(prior, request)
        if prior.workspace_changes and prior.final_message is None:
            receipt = prior.workspace_changes[-1].receipt
            if receipt is not None and receipt.status != "applied":
                message = WORKSPACE_RECEIPT_TEXT[receipt.status]
                return ConversationTurnView(
                    session_id=session_id, turn_id=run_ref, disposition="limitation",
                    message=ConversationMessage(role="assistant", content=message), todo=todo,
                )
        if prior.final_message is not None:
            resources = self._deferred_delivery_resources(prior)
            if validate_delivery and prior.final_message.disposition == "answer":
                self.policy.verify(prior, restoring=True)
            return ConversationTurnView(
                resources=resources,
                turn_id=run_ref,
                session_id=session_id,
                disposition=prior.final_message.disposition,
                message=ConversationMessage(
                    role="assistant", content=prior.final_message.message
                ),
                todo=todo, plan_mode=prior.plan_mode,
                failure=prior.failure,
            )
        if self.policy.deferred is not None and prior.job_result is None:
            parent = parent_task(prior)
            if self.deliveries.deferred_closed(parent):
                return ConversationTurnView(turn_id=run_ref, session_id=session_id, disposition="limitation",
                    message=ConversationMessage(role="assistant", content=DEFERRED_CLOSED_TEXT),
                    resources=self._deferred_delivery_resources(prior), todo=todo)
            if (wait := self.deliveries.waiting_for(parent)) is not None:
                return ConversationTurnView(turn_id=run_ref, session_id=session_id, disposition="waiting_results",
                    message=ConversationMessage(role="assistant", content=wait.progress or WAITING_TEXT),
                    todo=todo)
        return None

    def _deferred_delivery_resources(self, trace: InteractionTrace) -> tuple[ArtifactResourceItem, ...]:
        if self.artifact_port is None or self.policy.deferred is None:
            return ()
        parent = result_owner(trace)
        owners = (parent, trace.goal_job_origin) if trace.goal_job_origin is not None else (parent,)
        notices = tuple(notice for owner in owners
                        for notice in self.deliveries.reportable_deliveries(owner, consumer=trace.turn_id))
        explicit = tuple(item.consumed_notice for item in trace.inputs
                         if isinstance(item, ActionObservation) and item.consumed_notice is not None)
        return delivery_resource_items(trace.principal, (*notices, *explicit),
            partial(self.artifact_port.resource_item, principal=trace.principal, owner=trace.principal))

    def interaction_view(self, trace: InteractionTrace, request: PendingInteraction) -> ConversationTurnView:
        return ConversationTurnView(session_id=trace.session_id, turn_id=trace.turn_id,
            disposition=request.disposition, pending_interaction=request, todo=todo_for_turn(trace, self.journal), plan_mode=trace.plan_mode,
            message=ConversationMessage(role="assistant", content=request.notice(self.prompts)))

    @staticmethod
    def _answer_submission(
        decision: FinalMessage, *, run_ref: str, principal: AuthenticatedPrincipal, turn: int,
    ) -> SubmittedFinal:
        return SubmittedFinal(
            action_id=f"final-{turn}",
            resource_ref=ResourceRef(resource_id=f"{run_ref}:final", resource_type="conversation_final",
                                     owner=principal, revision=turn),
            final=decision,
        )

    def pending_final_candidate(self, inputs: list[InteractionInput], trace: InteractionTrace) -> FinalMessage | None:
        candidate = self._submitted_final(inputs, trace)
        if candidate is not None and candidate.disposition == "answer" and self.inputs.has_pending_team_message(trace.turn_id):
            # Let the next model step claim the message that blocks this answer's commit.
            return None
        return candidate

    @staticmethod
    def _submitted_final(inputs: list[InteractionInput], trace: InteractionTrace) -> FinalMessage | None:
        index = next((i for i in range(len(inputs) - 1, -1, -1) if isinstance(inputs[i], SubmittedFinal)), None)
        if index is None:
            return None
        if trace.steering and trace.steering[-1].after_step >= inputs[index].resource_ref.revision:
            return None
        if any(isinstance(item, (DecisionFeedback, ActionObservation)) for item in inputs[index + 1:]):
            return None
        return inputs[index].final

    def submit(
        self, work: TurnProgress, trace: InteractionTrace, decision: FinalMessage,
    ) -> ConversationTurnView | None:
        run_ref, session_id, principal = trace.turn_id, trace.session_id, trace.principal
        inputs, usage = work.inputs, work.usage
        step_no = trace.current_step_no
        prepared = self.policy.prepare(trace, usage, decision)
        if isinstance(prepared, DecisionFeedback):
            inputs.append(prepared)
            self.settlement.commit(work)
            return None
        decision = prepared
        if self._submitted_final(inputs, trace) != decision:
            inputs.append(self._answer_submission(decision, run_ref=run_ref, principal=principal, turn=step_no))
            self.settlement.commit(work)
        if decision.disposition == "answer":
            feedback = self.policy.verify(self.journal.get(run_ref), restoring=False)
            if feedback is not None:
                inputs.append(feedback)
                self.settlement.commit(work)
                return None
        if decision.disposition == "answer" and direct_user_task(trace):
            self.agent_events.before_answer(trace.turn_scope, step_no, lambda: bool(self.inputs.pending_steering(run_ref)))
        try:
            self.settlement.commit(work, final_message=decision)
        except ConversationDeferredPending:
            # The candidate is already durable. Recheck the inbox before resuming it.
            return None
        return ConversationTurnView(
            turn_id=run_ref,
            session_id=session_id,
            disposition=decision.disposition,
            resources=self._deferred_delivery_resources(self.journal.get(run_ref)),
            message=ConversationMessage(
                role="assistant", content=decision.message
            ),
            todo=todo_for_turn(trace, self.journal), plan_mode=self.journal.get(run_ref).plan_mode,
        )

    def limitation(
        self, work: TurnProgress, message: str, *,
        tool_intervals: tuple[ToolCallInterval, ...] = (),
    ) -> ConversationTurnView:
        final = FinalMessage(disposition="limitation", segments=(ConversationAnswerSegment(text=message),))
        self.settlement.commit(work, final_message=final, tool_intervals=tool_intervals)
        trace = self.journal.get(work.turn_id)
        return ConversationTurnView(
            turn_id=work.turn_id,
            session_id=trace.session_id,
            disposition="limitation",
            resources=self._deferred_delivery_resources(trace),
            message=ConversationMessage(
                role="assistant",
                content=final.message,
            ),
            todo=todo_for_turn(trace, self.journal),
        )
