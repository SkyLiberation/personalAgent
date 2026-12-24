"""Only the Web operations for existing turns are exported."""

from typing import Protocol

from personal_agent.application.conversation.approvals import (
    ApprovalDecision,
    ApprovalDecisionReceipt,
)
from personal_agent.application.conversation.models import ConversationTurnView
from personal_agent.application.conversation.plan_mode import (
    PlanModeCommand,
    PlanModeSelection,
    PlanReviewResolution,
    PlanReviewVote,
)
from personal_agent.application.conversation.user_questions import ClarificationReply
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    SessionId,
    TurnId,
)


class TurnController(Protocol):
    def resume(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: TurnId
    ) -> ConversationTurnView: ...

    def stop(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: TurnId
    ) -> ConversationTurnView: ...

    def set_plan_mode(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, command: PlanModeCommand
    ) -> PlanModeSelection: ...

    def answer_plan_review(
        self,
        principal: AuthenticatedPrincipal,
        session_id: SessionId,
        turn_id: TurnId,
        request_id: str,
        vote: PlanReviewVote,
    ) -> PlanReviewResolution: ...

    def answer_question(
        self,
        principal: AuthenticatedPrincipal,
        session_id: SessionId,
        turn_id: TurnId,
        request_id: str,
        answer: str,
    ) -> ClarificationReply: ...

    def decide_approval(
        self,
        principal: AuthenticatedPrincipal,
        session_id: SessionId,
        turn_id: TurnId,
        request_id: str,
        command_digest: str,
        decision: ApprovalDecision,
    ) -> ApprovalDecisionReceipt: ...
