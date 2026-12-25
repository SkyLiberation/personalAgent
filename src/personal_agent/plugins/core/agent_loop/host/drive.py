"""Schedule agent-loop work inside a writer lifetime owned by session-store."""

from personal_agent.application.conversation.deferred_results import result_owner
from personal_agent.application.conversation.errors import (
    ConversationFailure,
    ConversationModelRetryWaiting,
    ConversationOperationConflict,
    ConversationOperationNotFound,
    ConversationTurnBlocked,
    ConversationWriterBusy,
)
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.service import ConversationService
from personal_agent.application.conversation.session_goal import SessionGoalService
from personal_agent.application.conversation.session_inbox import (
    PendingWebTurn,
    WebInputUnavailable,
)
from personal_agent.application.conversation.turn_interactions import TurnInteractions
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId
from personal_agent.orchestration.session_host import SessionHost
from personal_agent.plugins.core.agent.plugin import Agents
from personal_agent.plugins.core.session_data.deferred_journal import (
    DeferredConversationJournal,
)
from personal_agent.plugins.core.session_data.journal import SessionSnapshot
from personal_agent.plugins.core.session_data.operations import (
    PlanModeStore,
    SessionInputs,
    SessionRecoverySource,
)
from personal_agent.plugins.core.session_store.store import Session, SessionStore

from .inbox import LoopInbox

SessionScope = tuple[AuthenticatedPrincipal, SessionId]


class SessionDrive:
    """The agent loop decides which work can advance while the session is held."""

    def __init__(
        self, sessions: SessionStore, agents: Agents, inbox: LoopInbox,
        goals: SessionGoalService | None, host: SessionHost, inputs: SessionInputs, plans: PlanModeStore,
        recovery: SessionRecoverySource, deferred: DeferredConversationJournal, interactions: TurnInteractions,
    ) -> None:
        self._inputs = inputs
        self._plans = plans
        self._recovery = recovery
        self._deferred = deferred
        self._interactions = interactions
        self._sessions = sessions
        self._agents = agents
        self._inbox = inbox
        self._goals = goals
        self._host = host

    def ready(self) -> tuple[SessionScope, ...]:
        unavailable = []
        for principal, session, kind in self._recovery.waiting_interaction_sessions():
            try:
                service = self._agents.root(principal, session)
            except ConversationOperationConflict:
                # A stale binding cannot be resumed or settled by another preset.
                continue
            if kind in {"question", "plan-review"}:
                available = service.channels.question_channel_open(principal, "web")
            else:
                available = service.channels.approval_channel_available(
                    principal, "web", workspace_session=session if kind == "workspace-approval" else None,
                )
            if not available:
                unavailable.append((principal, session))
        return tuple(dict.fromkeys((
            *self._recovery.ready_model_retry_sessions(),
            *unavailable,
            *self._plans.ready_plan_mode_sessions(),
            *((parent.principal, parent.session_id) for parent in self._recovery.ready_deferred_turns()),
            *self._inputs.pending_followup_sessions(),
        )))

    def goal_armed(self, scope: SessionScope) -> bool:
        return self._goals is not None and self._goals.is_armed(scope)

    def advance(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> bool:
        try:
            with self._sessions.open(principal, session_id) as (session, snapshot):
                return self._advance_locked(session, snapshot)
        except ConversationModelRetryWaiting:
            return False

    @staticmethod
    def _recover_web_turn(session: Session, tail: InteractionTrace, conversation: ConversationService) -> bool:
        try:
            return conversation.recover_web_turn(tail) is not None
        except ConversationFailure as exc:
            current = session.get(tail.turn_id)
            if current is not None and current.final_message is not None:
                return True
            if conversation.settle_host_failure(tail.turn_id, exc):
                return True
            raise

    def _advance_locked(self, session: Session, snapshot: SessionSnapshot) -> bool:
        principal, session_id = session.principal, session.session_id
        tail, head = snapshot.tail, snapshot.head
        try:
            conversation = self._agents.resume(snapshot)
        except ConversationOperationConflict:
            if head is None:
                raise
            self._inputs.reject_session_input(principal, session_id, head.client_request_id, "preset_changed")
            return True
        allowed = self._ready_results(session)
        if tail is not None and tail.final_message is None:
            outcome = self._resume_active(session, conversation, tail, allowed)
            if outcome is not None:
                return outcome
        if head is not None:
            return self._advance_head(session, conversation, head)
        for parent in allowed:
            if (self._goals is not None and self._deferred.job_result_candidates(parent)
                    and conversation.continue_session_goal(principal, session_id, job_origin=parent)):
                return True
            if conversation.advance_deferred(parent) is not None:
                return True
        if not self.goal_armed((principal, session_id)):
            return False
        self._host.preflight_web(principal)
        return conversation.continue_session_goal(principal, session_id)

    def _ready_results(self, session: Session) -> tuple[ParentTaskBinding, ...]:
        principal, session_id = session.principal, session.session_id
        allowed = []
        for parent in self._recovery.ready_deferred_turns(principal=principal, session_id=session_id):
            origin = session.get(parent.turn_id)
            if origin is None or not self._host.entry_allowed(principal, origin.source_platform):
                self._deferred.close_deferred(parent)
                continue
            allowed.append(parent)
        return tuple(allowed)

    def _resume_active(
        self, session: Session, conversation: ConversationService, tail: InteractionTrace,
        allowed: tuple[ParentTaskBinding, ...],
    ) -> bool | None:
        """False holds the queue behind a wait. Only None permits other work."""
        principal = session.principal
        if tail.pending_approval and tail.pending_approval.origin.parent_call_id:
            # Acquiring this lease means the program waiting for a vote no longer exists.
            return self._interactions.refresh_approval(tail, available=lambda _: False).revision != tail.revision
        if tail.pending_question is not None or tail.awaiting_approval:
            # Only refresh a durable wait here. Follow-ups and job notices stay queued for this session.
            return conversation.refresh_waiting_interaction(tail).revision != tail.revision
        if self._host.entry_allowed(principal, "web") and self._plans.settle_queued_plan_cancellation(tail):
            return True
        if tail.pending_plan_review is not None:
            return self._interactions.close_unavailable_plan_review(
                tail, channel_available=conversation.channels.question_channel_open(principal, "web"),
            )
        current = result_owner(tail)
        if current in allowed:
            return conversation.advance_deferred(current) is not None
        if tail.source_platform == "web" and (
            tail.pending_main_decision is not None or tail.preparing_model_step is not None
            or self._plans.has_queued_plan_mode(tail)
        ):
            if self._host.entry_allowed(principal, "web") and self._recover_web_turn(session, tail, conversation):
                return True
        if self._host.entry_allowed(principal, "web") and self._inputs.pending_steering(tail.turn_id):
            return conversation.advance_deferred(current) is not None
        if self._inputs.is_bound_followup(tail.turn_id) and self._host.entry_allowed(principal, "web"):
            if self._recover_web_turn(session, tail, conversation):
                return True
        return None

    def _advance_head(self, session: Session, conversation: ConversationService, head: PendingWebTurn) -> bool:
        principal, session_id = session.principal, session.session_id
        if not self._host.entry_allowed(principal, "web"):
            return False
        try:
            self._inbox.check_attachments(principal, head.input_artifact_refs)
        except (PermissionError, KeyError, FileNotFoundError, ConversationOperationNotFound):
            self._inputs.reject_session_input(principal, session_id, head.client_request_id, "attachment_unavailable")
            return True
        try:
            conversation.respond(**head.response_args())
        except WebInputUnavailable:
            return True
        except ConversationOperationNotFound:
            if session.get(head.turn_id) is not None:
                raise
            self._inputs.reject_session_input(principal, session_id, head.client_request_id, "session_unavailable")
        except ConversationFailure as exc:
            trace = session.get(head.turn_id)
            if trace is not None and trace.final_message is not None:
                return True
            if exc.failure_stage == "application_persistence":
                raise
            if trace is None:
                self._inputs.reject_session_input(principal, session_id, head.client_request_id, "turn_unavailable")
            elif not conversation.settle_host_failure(head.turn_id, exc):
                raise
        except (ConversationTurnBlocked, ConversationWriterBusy):
            return False
        return True
