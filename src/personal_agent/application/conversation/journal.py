"""Conversation execution facts and their durable snapshot projection."""

from __future__ import annotations

from collections.abc import Callable
from threading import RLock

from pydantic import TypeAdapter, ValidationError

from personal_agent.application.bash_execution.models import canonical_digest
from personal_agent.kernel.contracts.goal import ConversationGoalMode
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, TurnId

from .errors import ConversationOperationConflict, ConversationOperationNotFound, ConversationSteeringPending
from .goal_commit import validate_goal_extension
from .journal_lock import exclusive_run_lock
from .model_history import validate_decision_extension
from .models import ConversationSessionSummary, InteractionTrace, SessionId, TurnSteering, TurnSteeringRequest
from .tool_admission import validate_accepted_tool_requests
from .workspace_changes import validate_workspace_progress

_TURN_ID = TypeAdapter(TurnId)
SESSION_TITLE_LENGTH = 80


def session_lock_key(principal: AuthenticatedPrincipal, session_id: SessionId) -> str:
    return canonical_digest({"principal": principal.model_dump(mode="json"),
                             "session_id": session_id})


def validate_turn_ref(run_ref: str | None) -> None:
    try:
        _TURN_ID.validate_python(run_ref)
    except ValidationError:
        raise ValueError("invalid conversation turn reference") from None


class InMemoryInteractionJournal:
    """Store and validate ordered conversation revisions."""

    def __init__(self) -> None:
        self._traces: dict[str, InteractionTrace] = {}
        self._lock = RLock()
        self._pending_steering: dict[str, tuple[TurnSteeringRequest, ...]] = {}

    def exclusive_run(self, run_ref: str):
        validate_turn_ref(run_ref)
        return exclusive_run_lock(f"memory:{id(self)}:{run_ref}", None)

    def exclusive_session(self, *, principal: AuthenticatedPrincipal, session_id: SessionId):
        key = session_lock_key(principal, session_id)
        return exclusive_run_lock(f"memory:{id(self)}:conversation:{key}", None)

    def put(
        self, trace: InteractionTrace, *, expected_revision: int | None = None
    ) -> None:
        with self.exclusive_run(trace.turn_id):
            with self._lock:
                previous = self.get(trace.turn_id)
                self._check_revision(trace, previous, expected_revision)
                queued = self._pending_steering.get(trace.turn_id, ())
                claimed = self.check_steering_commit(trace, previous, queued)
                self._traces[trace.turn_id] = trace
                if claimed:
                    self._pending_steering[trace.turn_id] = queued[claimed:]

    @staticmethod
    def validate_steering_submission(
        trace: InteractionTrace | None, scope: ExecutionScope, request: TurnSteeringRequest,
        queued: tuple[TurnSteeringRequest, ...], *, active: bool,
    ) -> bool:
        if trace is None or trace.principal != scope.principal or trace.session_id != scope.session_id:
            raise ConversationOperationNotFound("interaction turn not found")
        existing = next((item for item in (*trace.steering, *queued)
                         if item.client_request_id == request.client_request_id), None)
        if existing is not None:
            if existing.text != request.text:
                raise ConversationOperationConflict("补充指令请求标识已用于不同内容")
            return False
        if (not active or trace.final_message is not None or trace.bash_profile_digest is not None
                or trace.workspace_changes
                or any(item.plan_waiting for record in trace.responded_steps[-1:] for item in record.dispositions)):
            raise ConversationOperationConflict("当前轮次不再接收补充指令")
        return True

    def submit_steering(self, scope: ExecutionScope, request: TurnSteeringRequest, *, active: bool) -> None:
        with self._lock:
            queued = self.pending_steering(scope.turn_id)
            if self.validate_steering_submission(self.get(scope.turn_id), scope, request, queued, active=active):
                self._pending_steering[scope.turn_id] = (*queued, request)

    def pending_steering(self, run_ref: str) -> tuple[TurnSteeringRequest, ...]:
        with self._lock:
            return self._pending_steering.get(run_ref, ())

    def claim_steering(self, scope: ExecutionScope) -> InteractionTrace:
        pending = self.pending_steering(scope.turn_id)
        if not pending:
            return self.get(scope.turn_id)
        return self.update(scope, lambda trace: trace.model_copy(update={
            "revision": trace.revision + 1,
            "steering": (*trace.steering, *(TurnSteering(
                **request.model_dump(), after_step=trace.current_step_no,
            ) for request in pending)),
        }))

    @staticmethod
    def check_steering_commit(trace, previous, queued: tuple[TurnSteeringRequest, ...]) -> int:
        existing = previous.steering if previous is not None else ()
        if trace.steering[:len(existing)] != existing:
            raise ConversationOperationConflict("已接续的补充指令不可改写")
        claimed = trace.steering[len(existing):]
        if tuple(TurnSteeringRequest(client_request_id=item.client_request_id, text=item.text)
                 for item in claimed) != queued[:len(claimed)]:
            raise ConversationOperationConflict("补充指令必须按入队顺序接续")
        if claimed and (previous is None or any(item.after_step != previous.current_step_no for item in claimed)):
            raise ConversationOperationConflict("补充指令必须绑定到上一已完成模型步骤")
        if trace.final_message is not None and queued[len(claimed):]:
            raise ConversationSteeringPending()
        return len(claimed)

    def _check_revision(self, trace, previous, expected_revision):
        if previous == trace:
            return
        expected = (
            trace.revision - 1 if expected_revision is None else expected_revision
        )
        if (
            previous.revision if previous else 0
        ) != expected or trace.revision != expected + 1:
            raise ConversationOperationConflict("interaction journal revision changed")
        if previous is not None and (
            previous.principal != trace.principal
            or previous.session_id != trace.session_id
            or previous.messages != trace.messages
            or previous.input_artifact_refs != trace.input_artifact_refs
            or previous.deployment_digest != trace.deployment_digest
            or previous.bash_authorization_digest != trace.bash_authorization_digest
            or previous.answer_protocol_version != trace.answer_protocol_version
            or previous.answer_result_binding != trace.answer_result_binding
            or previous.feature_flags_binding != trace.feature_flags_binding
            or previous.tool_profile_binding != trace.tool_profile_binding
            or previous.skill_scope_digest != trace.skill_scope_digest
            or previous.goal_mode != trace.goal_mode
            or previous.run_deadline_at != trace.run_deadline_at
            or previous.max_execution_seconds != trace.max_execution_seconds
        ):
            raise ConversationOperationConflict(
                "interaction journal input binding changed"
            )
        if trace.goal_mode is ConversationGoalMode.DISABLED and (trace.goal_operations or trace.action_goal_reviews):
            raise ConversationOperationConflict("The session has no Goal module to own these facts")
        if previous is not None:
            validate_decision_extension(previous, trace)
            validate_workspace_progress(previous.workspace_changes, trace.workspace_changes)
            validate_goal_extension(previous, trace, self)
            validate_accepted_tool_requests(previous, trace)

    def update(
        self,
        execution_scope: ExecutionScope,
        change: Callable[[InteractionTrace], InteractionTrace],
    ) -> InteractionTrace:
        with self.exclusive_run(execution_scope.turn_id):
            latest = self.get(execution_scope.turn_id)
            if latest is None:
                raise ConversationOperationNotFound("interaction run not found")
            if (
                latest.principal != execution_scope.principal
                or latest.session_id != execution_scope.session_id
            ):
                raise PermissionError("interaction journal scope mismatch")
            updated = change(latest)
            if updated == latest:
                return latest
            updated = InteractionTrace.model_validate(updated.model_dump(mode="python"))
            self.put(updated, expected_revision=latest.revision)
            return updated

    def get(self, turn_id: str) -> InteractionTrace | None:
        validate_turn_ref(turn_id)
        with self._lock:
            return self._traces.get(turn_id)

    def session_runs(self, *, principal: AuthenticatedPrincipal, session_id: SessionId) -> tuple[InteractionTrace, ...]:
        with self._lock:
            candidates = tuple(self._traces.values())
        return tuple(sorted((trace for trace in candidates
                             if trace.principal == principal and trace.session_id == session_id),
                            key=lambda trace: (len(trace.messages), trace.turn_id)))

    def list_sessions(self, *, principal: AuthenticatedPrincipal) -> tuple[ConversationSessionSummary, ...]:
        with self._lock:
            groups: dict[SessionId, list[InteractionTrace]] = {}
            for trace in self._traces.values():
                if trace.principal == principal:
                    groups.setdefault(trace.session_id, []).append(trace)
        return tuple(
            ConversationSessionSummary(
                session_id=session_id,
                title=turns[0].messages[0].content[:SESSION_TITLE_LENGTH],
                latest_turn_id=max(turns, key=lambda trace: len(trace.messages)).turn_id,
            )
            for session_id, turns in sorted(groups.items())
        )

    def last_turn(self, *, principal: AuthenticatedPrincipal, session_id: SessionId) -> InteractionTrace | None:
        turns = self.session_runs(principal=principal, session_id=session_id)
        return turns[-1] if turns else None

    def read_frozen_history(self, trace: InteractionTrace) -> tuple[InteractionTrace, ...]:
        """Read the in-memory session through the requested turn."""
        return tuple(item for item in self.session_runs(principal=trace.principal, session_id=trace.session_id)
                     if len(item.messages) <= len(trace.messages))

__all__ = [
    "ConversationOperationNotFound",
    "InMemoryInteractionJournal",
]
