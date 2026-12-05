"""Arbitrate one session writer for resumed work, user requests, results, and Goals."""

from collections.abc import Callable

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation import ConversationService
from personal_agent.application.conversation.deferred_results import result_owner
from personal_agent.application.conversation.errors import (
    ConversationFailure, ConversationInputError, ConversationOperationNotFound, ConversationTurnBlocked, ConversationWriterBusy,
)
from personal_agent.application.conversation.session_goal import SessionGoalService, is_goal_command
from personal_agent.application.conversation.session_inbox import FollowupInput, SessionInput, SessionInputReceipt
from personal_agent.infra.storage.sqlite_conversation_journal import SqliteInteractionJournal
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId


SessionScope = tuple[AuthenticatedPrincipal, SessionId]


class SessionDrive:
    def __init__(
        self, journal: SqliteInteractionJournal, conversation: ConversationService, artifacts: ArtifactService,
        goals: SessionGoalService | None, *, entry_allowed: Callable[[AuthenticatedPrincipal, str], bool],
    ) -> None:
        self._journal = journal
        self._conversation = conversation
        self._artifacts = artifacts
        self._goals = goals
        self._entry_allowed = entry_allowed
        self._on_turn_stopping: Callable[[], None] | None = None

    def set_turn_stopping(self, callback: Callable[[], None] | None) -> None:
        self._on_turn_stopping = callback

    def has_goal(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> bool:
        return self._goals is not None and self._goals.get(principal, session_id).goal is not None

    def _check_attachments(self, principal: AuthenticatedPrincipal, refs) -> None:
        if len(set(refs)) != len(refs):
            raise ConversationInputError("输入附件引用重复")
        for ref in refs:
            if ref.resource_type != "artifact" or ref.owner != principal:
                raise PermissionError("输入附件未经授权")
            self._artifacts.describe_upload(ref, principal=principal, owner=principal)

    def submit(self, principal: AuthenticatedPrincipal, session_id: SessionId, item: SessionInput) -> SessionInputReceipt:
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")
        existing = self._journal.session_input(principal, session_id, item.client_request_id, replay=item)
        if existing is not None:
            return existing
        if is_goal_command(item.text):
            raise ConversationInputError("请通过会话 Goal 入口提交命令")
        if isinstance(item, FollowupInput):
            self._check_attachments(principal, item.input_artifact_refs)
        return self._journal.submit_session_input(principal, session_id, item,
            goal_session_exists=self.has_goal(principal, session_id))

    def ready(self) -> tuple[SessionScope, ...]:
        return tuple(dict.fromkeys((
            *((parent.principal, parent.session_id) for parent in self._journal.ready_deferred_turns()),
            *self._journal.pending_followup_sessions(),
        )))

    def advance(self, principal: AuthenticatedPrincipal, session_id: SessionId, *, goal: bool = False) -> bool:
        with self._journal.exclusive_session(principal=principal, session_id=session_id):
            return self._advance_locked(principal, session_id, goal=goal)

    def _advance_locked(self, principal: AuthenticatedPrincipal, session_id: SessionId, *, goal: bool) -> bool:
        journal = self._journal
        conversation = self._conversation
        tail = journal.last_turn(principal=principal, session_id=session_id)
        allowed = []
        for parent in journal.ready_deferred_turns(principal=principal, session_id=session_id):
            origin = journal.get(parent.turn_id)
            if origin is None or not self._entry_allowed(principal, origin.source_platform):
                journal.close_deferred(parent)
                continue
            allowed.append(parent)
        if tail is not None and tail.final_message is None:
            current = result_owner(tail)
            if current in allowed:
                return conversation.advance_deferred(current) is not None
            if self._entry_allowed(principal, "web") and journal.pending_steering(tail.turn_id):
                return conversation.advance_deferred(current) is not None
            if journal.is_bound_followup(tail.turn_id) and self._entry_allowed(principal, "web"):
                try:
                    if conversation.recover_web_turn(tail, on_turn_stopping=self._on_turn_stopping) is not None:
                        return True
                except ConversationFailure as exc:
                    if conversation.settle_host_failure(tail.turn_id, exc):
                        return True
                    raise
        head = journal.pending_followup(principal, session_id)
        if head is not None:
            if not self._entry_allowed(principal, "web"):
                return False
            try:
                self._check_attachments(principal, head.input_artifact_refs)
            except (PermissionError, KeyError, FileNotFoundError, ConversationOperationNotFound):
                journal.reject_session_input(principal, session_id, head.client_request_id, "attachment_unavailable")
                return True
            try:
                conversation.respond(**head.response_args(), on_turn_stopping=self._on_turn_stopping)
            except ConversationOperationNotFound:
                if journal.get(head.turn_id) is not None:
                    raise
                journal.reject_session_input(principal, session_id, head.client_request_id, "session_unavailable")
            except ConversationFailure as exc:
                if not exc.retryable and journal.get(head.turn_id) is None:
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
