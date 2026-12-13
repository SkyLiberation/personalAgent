"""Validate final candidates and restore user-visible turn outcomes."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import partial

from personal_agent.application.artifacts.models import ArtifactResourceItem
from personal_agent.application.retrieval_experiment.delivery import DeliveryIncomplete
from personal_agent.kernel.contracts.answer_result import ConversationAnswerSegment
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.kernel.prompt_registry import PromptCatalog

from .answer_results import DirectAnswerResult
from .artifact_sources import delivery_resource_items
from .deferred_results import (
    DEFERRED_CLOSED_TEXT,
    WAITING_TEXT,
    result_owner,
)
from .deferred_runtime import DeferredConversation, parent_task
from .errors import (
    ConversationDeferredPending,
    ConversationFailure,
)
from .agent_events import AgentEvents
from .interaction_views import PendingInteraction, pending_interaction
from .journal import InMemoryInteractionJournal
from .model_invocations import ConversationModelInvocations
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
    ToolCallProposal,
)
from .plan_mode import direct_user_task
from .plan_mode_tools import required_plan_review_feedback
from .ports import InteractionArtifactPort
from .research_delivery import ResearchExperimentCompletionUseCase
from .step_settlement import StepSettlement, TurnProgress
from .todo import TodoSnapshot
from .workspace_changes import WORKSPACE_RECEIPT_TEXT


@dataclass(frozen=True, slots=True)
class FinalDelivery:
    agent_events: AgentEvents
    journal: InMemoryInteractionJournal
    settlement: StepSettlement
    deferred: DeferredConversation | None
    answer_result: DirectAnswerResult
    prompts: PromptCatalog
    experiment_completion: ResearchExperimentCompletionUseCase | None
    artifact_port: InteractionArtifactPort | None
    model_invocations: ConversationModelInvocations

    def recorded_turn_view(
        self, prior: InteractionTrace, todo: TodoSnapshot | None,
        *, validate_delivery: bool = True,
    ) -> ConversationTurnView | None:
        session_id, run_ref = prior.session_id, prior.turn_id
        if (request := pending_interaction(prior)) is not None:
            return self.interaction_view(prior, request, todo)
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
            if validate_delivery and prior.deployment_digest is not None and prior.final_message.disposition == "answer":
                if self.experiment_completion is None:
                    raise ConversationFailure(self.prompts.render('conversation.service.experiment_restore_validation_unavailable'))
                self.experiment_completion.validate(prior)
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
        if self.deferred is not None and prior.job_result is None:
            parent = parent_task(prior)
            if self.journal.deferred_closed(parent):
                return ConversationTurnView(turn_id=run_ref, session_id=session_id, disposition="limitation",
                    message=ConversationMessage(role="assistant", content=DEFERRED_CLOSED_TEXT),
                    resources=self._deferred_delivery_resources(prior), todo=todo)
            if (wait := self.journal.waiting_for(parent)) is not None:
                return ConversationTurnView(turn_id=run_ref, session_id=session_id, disposition="waiting_results",
                    message=ConversationMessage(role="assistant", content=wait.progress or WAITING_TEXT),
                    todo=todo)
        return None

    def _deferred_delivery_resources(self, trace: InteractionTrace) -> tuple[ArtifactResourceItem, ...]:
        if self.artifact_port is None or self.deferred is None:
            return ()
        parent = result_owner(trace)
        owners = (parent, trace.goal_job_origin) if trace.goal_job_origin is not None else (parent,)
        notices = tuple(notice for owner in owners
                        for notice in self.journal.reportable_deliveries(owner, consumer=trace.turn_id))
        explicit = tuple(item.consumed_notice for item in trace.inputs
                         if isinstance(item, ActionObservation) and item.consumed_notice is not None)
        return delivery_resource_items(trace.principal, (*notices, *explicit),
            partial(self.artifact_port.resource_item, principal=trace.principal, owner=trace.principal))

    def interaction_view(self, trace: InteractionTrace, request: PendingInteraction,
                          todo: TodoSnapshot | None) -> ConversationTurnView:
        return ConversationTurnView(session_id=trace.session_id, turn_id=trace.turn_id,
            disposition=request.disposition, pending_interaction=request, todo=todo, plan_mode=trace.plan_mode,
            message=ConversationMessage(role="assistant", content=request.notice(self.prompts)))

    def _experiment_completion_feedback(self, error: DeliveryIncomplete) -> DecisionFeedback:
        return DecisionFeedback(
            action_id="experiment-delivery", reason_code="experiment_delivery_incomplete",
            message=json.dumps([gap.model_dump(mode="json") for gap in error.gaps], ensure_ascii=False),
            required_repair=self.prompts.render('conversation.service.experiment_completion_repair'),
        )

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

    @staticmethod
    def pending_final_candidate(inputs: list[InteractionInput], trace: InteractionTrace) -> FinalMessage | None:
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
        inputs, usage, todo = work.inputs, work.usage, work.todo
        step_no = trace.current_step_no
        if (self.deferred is not None and decision.disposition == "answer"
                and (feedback := self.deferred.delivery_feedback(
                    trace, usage, self.model_invocations, self.prompts)) is not None):
            inputs.append(feedback)
            self.settlement.commit(work)
            return None
        if (trace.plan_mode is not None and trace.plan_mode.active
                and direct_user_task(trace) and not self.answer_result.config.test_mode
                and decision.disposition == "answer"):
            inputs.append(required_plan_review_feedback(self.prompts))
            self.settlement.commit(work)
            return None
        if (trace.plan_mode is not None and trace.plan_mode.active and decision.disposition == "answer"
                and (not direct_user_task(trace) or self.answer_result.config.test_mode)):
            decision = FinalMessage(disposition="limitation", segments=(*decision.segments,
                ConversationAnswerSegment(text=self.prompts.get("conversation.plan_mode.channel_required").template)))
        if self.pending_final_candidate(inputs, trace) != decision:
            inputs.append(self._answer_submission(decision, run_ref=run_ref, principal=principal, turn=step_no))
            self.settlement.commit(work)
        if trace.deployment_digest is not None and decision.disposition == "answer":
            if self.experiment_completion is None:
                raise ConversationFailure(self.prompts.render('conversation.service.experiment_delivery_check_unavailable'))
            try:
                self.experiment_completion.validate(self.journal.get(run_ref))
            except DeliveryIncomplete as error:
                inputs.append(self._experiment_completion_feedback(error))
                self.settlement.commit(work)
                return None
        if decision.disposition == "answer" and direct_user_task(trace):
            self.agent_events.before_answer(trace.turn_scope, step_no, lambda: bool(self.journal.pending_steering(run_ref)))
        try:
            self.settlement.commit(work, final_message=decision)
        except ConversationDeferredPending:
            self.settlement.commit(work)
            return None
        return ConversationTurnView(
            turn_id=run_ref,
            session_id=session_id,
            disposition=decision.disposition,
            resources=self._deferred_delivery_resources(self.journal.get(run_ref)),
            message=ConversationMessage(
                role="assistant", content=decision.message
            ),
            todo=todo, plan_mode=self.journal.get(run_ref).plan_mode,
        )

    def budget_exhausted(
        self, work: TurnProgress, *,
        actions: tuple[ToolCallProposal, ...] = (),
        rejected_intervals: tuple[ToolCallInterval, ...] = (),
    ) -> ConversationTurnView:
        inputs = work.inputs
        message = self.prompts.render("conversation.service.execution_budget_limitation")
        inputs.extend(DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                                       reason_code="budget_exhausted", message=message, disposition="fail_closed").before_dispatch()
                      for action in actions)
        return self.limitation(work, message, tool_intervals=rejected_intervals)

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
            todo=work.todo,
        )
