"""Arbitrate one session writer for resumed work, user requests, results, and Goals."""

from personal_agent.application.conversation import ConversationService
from personal_agent.application.conversation.deferred_results import result_owner
from personal_agent.application.conversation.errors import (
    ConversationFailure, ConversationModelRetryWaiting, ConversationOperationConflict, ConversationOperationNotFound,
    ConversationTurnBlocked, ConversationWriterBusy,
)
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.session_inbox import WebInputUnavailable
from personal_agent.infra.storage.sqlite_conversation_journal import SqliteInteractionJournal
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId

from .agent_plugin import Agents
from .goal_host import InstalledGoal
from .loop_inbox import LoopInbox
from .session_host import SessionHost

SessionScope = tuple[AuthenticatedPrincipal, SessionId]


class SessionDrive:
    """The session-store plugin owns discovery, exclusive access and recovery order."""

    def __init__(
        self, journal: SqliteInteractionJournal, agents: Agents, inbox: LoopInbox,
        goal: InstalledGoal, host: SessionHost,
    ) -> None:
        self._journal = journal
        self._agents = agents
        self._inbox = inbox
        self._goals = goal.service
        self._host = host

    def ready(self) -> tuple[SessionScope, ...]:
        unavailable = []
        for principal, session, kind in self._journal.waiting_interaction_sessions():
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
            *self._journal.ready_model_retry_sessions(),
            *unavailable,
            *self._journal.ready_plan_mode_sessions(),
            *((parent.principal, parent.session_id) for parent in self._journal.ready_deferred_turns()),
            *self._journal.pending_followup_sessions(),
        )))

    def advance(self, principal: AuthenticatedPrincipal, session_id: SessionId, *, goal: bool = False) -> bool:
        try:
            with self._journal.exclusive_session(principal=principal, session_id=session_id):
                return self._advance_locked(principal, session_id, goal=goal)
        except ConversationModelRetryWaiting:
            return False

    def _recover_web_turn(self, tail: InteractionTrace, conversation: ConversationService) -> bool:
        try:
            return conversation.recover_web_turn(tail) is not None
        except ConversationFailure as exc:
            current = self._journal.get(tail.turn_id)
            if current is not None and current.final_message is not None:
                return True
            if conversation.settle_host_failure(tail.turn_id, exc):
                return True
            raise

    def _advance_locked(self, principal: AuthenticatedPrincipal, session_id: SessionId, *, goal: bool) -> bool:
        journal = self._journal
        tail = journal.last_turn(principal=principal, session_id=session_id)
        head = journal.pending_followup(principal, session_id)
        try:
            conversation = self._agents.resume(tail, head)
        except ConversationOperationConflict:
            if head is None:
                raise
            journal.reject_session_input(principal, session_id, head.client_request_id, "preset_changed")
            return True
        allowed = []
        for parent in journal.ready_deferred_turns(principal=principal, session_id=session_id):
            origin = journal.get(parent.turn_id)
            if origin is None or not self._host.entry_allowed(principal, origin.source_platform):
                journal.close_deferred(parent)
                continue
            allowed.append(parent)
        if tail is not None and tail.final_message is None:
            if tail.pending_question is not None or tail.awaiting_approval:
                # Only refresh a durable wait here. Follow-ups and job notices stay queued for this session.
                return conversation.refresh_waiting_interaction(tail).revision != tail.revision
            if self._host.entry_allowed(principal, "web") and journal.settle_queued_plan_cancellation(tail):
                return True
            if tail.pending_plan_review is not None:
                return journal.close_unavailable_plan_review(tail, channel_available=conversation.channels.question_channel_open(principal, "web"))
            current = result_owner(tail)
            if current in allowed:
                return conversation.advance_deferred(current) is not None
            if tail.source_platform == "web" and (
                tail.pending_main_decision is not None or tail.preparing_model_step is not None
                or journal.has_queued_plan_mode(tail)
            ):
                if self._host.entry_allowed(principal, "web") and self._recover_web_turn(tail, conversation):
                    return True
            if self._host.entry_allowed(principal, "web") and journal.pending_steering(tail.turn_id):
                return conversation.advance_deferred(current) is not None
            if journal.is_bound_followup(tail.turn_id) and self._host.entry_allowed(principal, "web"):
                if self._recover_web_turn(tail, conversation):
                    return True
        if head is not None:
            if not self._host.entry_allowed(principal, "web"):
                return False
            try:
                self._inbox.check_attachments(principal, head.input_artifact_refs)
            except (PermissionError, KeyError, FileNotFoundError, ConversationOperationNotFound):
                journal.reject_session_input(principal, session_id, head.client_request_id, "attachment_unavailable")
                return True
            try:
                conversation.respond(**head.response_args())
            except WebInputUnavailable:
                return True
            except ConversationOperationNotFound:
                if journal.get(head.turn_id) is not None:
                    raise
                journal.reject_session_input(principal, session_id, head.client_request_id, "session_unavailable")
            except ConversationFailure as exc:
                trace = journal.get(head.turn_id)
                if trace is not None and trace.final_message is not None:
                    return True
                if exc.failure_stage == "application_persistence":
                    raise
                if trace is None:
                    journal.reject_session_input(principal, session_id, head.client_request_id, "turn_unavailable")
                elif not conversation.settle_host_failure(head.turn_id, exc):
                    raise
            except (ConversationTurnBlocked, ConversationWriterBusy):
                return False
            return True
        for parent in allowed:
            if (self._goals is not None and journal.job_result_candidates(parent)
                    and conversation.continue_session_goal(principal, session_id, job_origin=parent)):
                return True
            if conversation.advance_deferred(parent) is not None:
                return True
        return goal and self._goals is not None and conversation.continue_session_goal(principal, session_id)
