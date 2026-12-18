"""Mandatory checks on either side of the durable answer candidate."""

from dataclasses import dataclass

from personal_agent.kernel.prompt_registry import PromptCatalog

from .deferred_runtime import DeferredConversation
from .errors import ConversationFailure
from .execution_profile import ExecutionProfiles
from personal_agent.plugins.core.session_data.model_invocations import ConversationModelInvocations
from .models import CommittedUsage, DecisionFeedback, FinalMessage, InteractionTrace
from .plan_mode_tools import review_answer


@dataclass(frozen=True, slots=True)
class DeliveryPolicy:
    deferred: DeferredConversation | None
    invocations: ConversationModelInvocations
    profiles: ExecutionProfiles
    prompts: PromptCatalog
    test_mode: bool

    def prepare(self, trace: InteractionTrace, usage: CommittedUsage,
                decision: FinalMessage) -> FinalMessage | DecisionFeedback:
        if decision.disposition != "answer":
            return decision
        if self.deferred is not None:
            feedback = self.deferred.delivery_feedback(trace, usage, self.invocations, self.prompts)
            if feedback is not None:
                return feedback
        return review_answer(trace, decision, prompts=self.prompts, test_mode=self.test_mode)

    def verify(self, trace: InteractionTrace, *, restoring: bool) -> DecisionFeedback | None:
        feedback = self.profiles.verify(trace, restoring=restoring)
        if restoring and feedback is not None:
            raise ConversationFailure(feedback.message)
        return feedback
