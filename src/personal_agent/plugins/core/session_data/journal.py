"""Conversation execution facts and their durable snapshot projection."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from pydantic import TypeAdapter, ValidationError

from personal_agent.application.bash_execution.models import canonical_digest
from personal_agent.application.conversation.analysis_tasks import TaskHistorySource
from personal_agent.application.conversation.errors import (
    ConversationOperationConflict,
    ConversationOperationNotFound,
)
from personal_agent.application.conversation.mcp_approvals import (
    validate_mcp_approval_progress,
)
from personal_agent.application.conversation.model_history import (
    validate_decision_extension,
)
from personal_agent.application.conversation.models import (
    ConversationSessionSummary,
    DelegatedTurnSource,
    InteractionTrace,
    SessionId,
)
from personal_agent.application.conversation.plan_mode import (
    direct_user_task,
    user_task,
)
from personal_agent.application.conversation.session_events import TurnSubscriptions
from personal_agent.application.conversation.session_inbox import (
    PendingWebTurn,
    SessionInput,
    SessionInputReceipt,
)
from personal_agent.application.conversation.user_questions import (
    validate_question_progress,
)
from personal_agent.application.conversation.workspace_changes import (
    validate_workspace_progress,
)
from personal_agent.kernel.contracts.background import ParentTaskBinding
from .commits import Scope, scope_key
from .identity import SessionHeader
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
    TurnId,
)
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.plugins.core.tools.admission import validate_accepted_tool_requests

if TYPE_CHECKING:
    from .deferred_journal import DeferredTurnTransaction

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


def model_work_ready_at(trace: InteractionTrace) -> float | None:
    if trace.final_message is not None or trace.source_platform != "web" or trace.session_id.startswith("child_"):
        return None
    if trace.pending_approval and trace.pending_approval.origin.parent_call_id:
        # The live owner holds the session lease. A new owner must close an orphaned program.
        return 0.0
    if trace.pending_question is not None or trace.awaiting_approval or trace.pending_plan_review is not None:
        return trace.run_deadline_at.timestamp() if trace.run_deadline_at is not None else None
    plan = trace.pending_model_retry
    if plan is not None:
        return min(plan.retry_at, trace.run_deadline_at or plan.retry_at).timestamp()
    if trace.pending_main_decision is not None or trace.preparing_model_step is not None:
        return 0.0
    return None


@dataclass(frozen=True, slots=True)
class SessionSnapshot:
    """Root identity, tail and oldest pending input from one snapshot. Child sessions bind on delegation."""

    tail: InteractionTrace | None
    head: PendingWebTurn | None
    header: SessionHeader | None

    @property
    def binding(self) -> AgentPreset | None:
        if self.header is not None:
            return self.header.agent_preset
        return self.tail.agent_binding if self.tail is not None else None


class ReadonlySessionData(TaskHistorySource, Protocol):
    """Independent reads of committed facts. No writer acquisition or recovery."""

    def require_session(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None: ...

    def session_inputs(self, principal: AuthenticatedPrincipal, session_id: SessionId, *, after: int = 0,
                       limit: int = 100) -> tuple[SessionInputReceipt, ...]: ...

    def session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str,
                      *, replay: SessionInput | None = None) -> SessionInputReceipt | None: ...

    def open(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SessionSnapshot: ...

    def last_turn(self, *, principal: AuthenticatedPrincipal, session_id: SessionId) -> InteractionTrace | None: ...

    def list_sessions(self, *, principal: AuthenticatedPrincipal) -> tuple[ConversationSessionSummary, ...]: ...

    def get_revision(self, turn_id: TurnId, revision: int) -> InteractionTrace | None: ...


class TurnJournal(Protocol):
    """Guarded turn transactions used by revision, interaction and deferred services."""

    @property
    def readonly(self) -> ReadonlySessionData: ...

    @property
    def subscriptions(self) -> TurnSubscriptions: ...

    def open_writer(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> AbstractContextManager[None]: ...

    def exclusive_run(self, run_ref: str) -> AbstractContextManager[None]: ...

    def turn(self, turn_id: TurnId, *, write: bool = False, scope: Scope | None = None,
             guards: tuple[str, ...] = ()) -> AbstractContextManager[DeferredTurnTransaction]: ...


class SessionData:
    """Session history and guarded revision writes for one deployment."""

    def __init__(self, journal: TurnJournal) -> None:
        self._store = journal
        self.readonly = journal.readonly
        self.subscriptions = journal.subscriptions

    @contextmanager
    def open_writer(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> Iterator[ReadonlySessionData]:
        """Expose the reader sharing this writer's snapshot cache for the lease lifetime."""
        with self._store.open_writer(principal, session_id):
            yield self.readonly

    def exclusive_run(self, run_ref: str) -> AbstractContextManager[None]:
        return self._store.exclusive_run(run_ref)

    def get(self, turn_id: str) -> InteractionTrace | None:
        return self.readonly.get(turn_id)

    def session_runs(self, *, principal: AuthenticatedPrincipal, session_id: SessionId) -> tuple[InteractionTrace, ...]:
        return self.readonly.session_runs(principal=principal, session_id=session_id)

    def read_frozen_history(self, trace: InteractionTrace) -> tuple[InteractionTrace, ...]:
        return self.readonly.read_frozen_history(trace)

    def child_activations(self, parent: ParentTaskBinding, *, active_only: bool = False) -> tuple[DelegatedTurnSource, ...]:
        return self.readonly.child_activations(parent, active_only=active_only)

    def put(
        self, trace: InteractionTrace, *, expected_revision: int | None = None
    ) -> None:
        scope = scope_key(trace.principal, trace.session_id)
        with self.exclusive_run(trace.turn_id), self._store.turn(trace.turn_id, write=True, scope=scope) as turn:
            turn.trace = trace
            turn.expected_revision = expected_revision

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

    def update_execution(
        self, scope: ExecutionScope, change: Callable[[InteractionTrace], InteractionTrace],
    ) -> None:
        """Commit command and receipt changes under the owning session's lock."""
        with self._store.turn(scope.turn_id, write=True) as turn:
            trace = turn.trace
            if trace is None or (trace.principal, trace.session_id) != (scope.principal, scope.session_id):
                raise PermissionError("执行记录与当前轮次作用域不符")
            updated = change(trace)
            if updated != trace:
                turn.trace = validate_trace_change(updated, trace)
                turn.expected_revision = trace.revision


def validate_trace_change(changed: InteractionTrace, trace: InteractionTrace) -> InteractionTrace:
    if changed.turn_id != trace.turn_id:
        raise ConversationOperationConflict("后台结果不能改写所属轮次")
    return InteractionTrace.model_validate(changed.model_dump(mode="python"))


def _check_plan_commit(trace: InteractionTrace, previous: InteractionTrace | None) -> None:
    before = previous.plan_mode if previous is not None else None
    after = trace.plan_mode
    if before == after:
        return
    if after is None or not user_task(trace) or after.turn_id != trace.turn_id:
        raise ConversationOperationConflict("规划必须绑定同一个直接用户轮次")
    if before is None:
        if after.reviews or after.decisions or after.cancelled:
            raise ConversationOperationConflict("首次进入规划时不可写入审阅或决定")
        return
    if ((before.plan_id, before.turn_id, before.entry, before.entered_after_step) !=
        (after.plan_id, after.turn_id, after.entry, after.entered_after_step)
            or before.cancelled or after.reopened_after_revision < before.reopened_after_revision
            or after.reviews[:len(before.reviews)] != before.reviews
            or after.decisions[:len(before.decisions)] != before.decisions):
        raise ConversationOperationConflict("已提交的规划和版本历史不可改写")
    new_reviews = after.reviews[len(before.reviews):]
    new_decisions = after.decisions[len(before.decisions):]
    if len(new_reviews) > 1 or len(new_decisions) > 1 or (new_reviews and new_decisions):
        raise ConversationOperationConflict("一次提交只可发布一个审阅版本或用户决定")
    if after.reopened_after_revision != before.reopened_after_revision and (
            before.phase != "approved" or after.reopened_after_revision != before.revision or new_reviews or new_decisions):
        raise ConversationOperationConflict("只能在已批准版本之后重新开启规划")
    if new_reviews:
        review = new_reviews[0]
        if not direct_user_task(trace) or before.phase != "planning" or not any(record.step_no == review.step_no and any(
                item.operation == "exit_plan_mode" and item.call_id == review.call_id
                and item.status == "accepted" and item.plan_revision == review.revision
                for item in record.dispositions) for record in trace.model_decisions):
            raise ConversationOperationConflict("方案版本必须绑定当前模型步骤的送审调用")
    if new_decisions:
        review = previous.pending_plan_review
        decision = new_decisions[0]
        if (review is None or (decision.call_id, decision.plan_id, decision.revision, decision.after_step)
                != (review.call_id, review.plan_id, review.revision, review.step_no)
                or trace.inputs != previous.inputs or trace.model_decisions != previous.model_decisions):
            raise ConversationOperationConflict("计划决定必须绑定原轮的待审版本")
    if after.cancelled and trace.final_message is None:
        raise ConversationOperationConflict("取消规划必须结束原轮")


def _check_todo_commit(trace: InteractionTrace, previous: InteractionTrace | None) -> None:
    prior = previous.todo_revisions if previous is not None else ()
    current = trace.todo_revisions
    updates = current[len(prior):]
    if current[:len(prior)] != prior or len(updates) > 1:
        raise ConversationOperationConflict("待办修订只能顺序追加")
    if updates and (updates[0].ref.writer_turn_id != trace.turn_id or not any(
            call.operation == "todo_write" and call.status == "accepted" and call.todo_ref == updates[0].ref
            for record in trace.model_decisions for call in record.dispositions)):
        raise ConversationOperationConflict("待办修订必须绑定本轮接纳的清单写入调用")


def validate_revision(trace: InteractionTrace, previous: InteractionTrace | None, expected_revision: int | None) -> None:
    if previous == trace:
        return
    expected = (
        trace.revision - 1 if expected_revision is None else expected_revision
    )
    if (
        previous.revision if previous else 0
    ) != expected or trace.revision != expected + 1:
        raise ConversationOperationConflict("interaction journal revision changed")
    _check_plan_commit(trace, previous)
    _check_todo_commit(trace, previous)
    validate_question_progress(previous.questions if previous is not None else (), trace.questions)
    history_before = previous.history_activations if previous is not None else ()
    activations = trace.history_activations[len(history_before):]
    if (trace.history_activations[:len(history_before)] != history_before or len(activations) > 1
            or any(item.revision != trace.revision for item in activations)):
        raise ConversationOperationConflict("已激活的模型历史不可改写")
    if previous is not None and (
        previous.principal != trace.principal
        or previous.session_id != trace.session_id
        or previous.source_platform != trace.source_platform
        or previous.input_source != trace.input_source
        or previous.inherited_read_only != trace.inherited_read_only
        or previous.goal_round != trace.goal_round
        or previous.goal_job_origin != trace.goal_job_origin
        or previous.job_result != trace.job_result
        or previous.direct_goal_command != trace.direct_goal_command
        or not (previous.execution_restrictions - {"plan_review"}).issubset(trace.execution_restrictions)
        or previous.messages != trace.messages
        or previous.input_artifact_refs != trace.input_artifact_refs
        or previous.deployment_digest != trace.deployment_digest
        or previous.bash_authorization_digest != trace.bash_authorization_digest
        or previous.answer_protocol_version != trace.answer_protocol_version
        or previous.answer_result_binding != trace.answer_result_binding
        or previous.agent_binding != trace.agent_binding
        or previous.skill_scope_digest != trace.skill_scope_digest
        or previous.run_deadline_at != trace.run_deadline_at
        or previous.max_execution_seconds != trace.max_execution_seconds
    ):
        raise ConversationOperationConflict(
            "interaction journal input binding changed"
        )
    prior_approvals = previous.mcp_approvals if previous is not None else ()
    validate_mcp_approval_progress(prior_approvals, trace.mcp_approvals)
    for operation in trace.mcp_approvals[len(prior_approvals):]:
        command = operation.command
        if (not operation.pending_approval or command.scope.principal != trace.principal
                or command.scope.session_id != trace.session_id or command.scope.turn_id != trace.turn_id
                or trace.pending_workspace_approval is not None or trace.final_message is not None):
            raise ConversationOperationConflict("新 MCP 审批请求缺少独立的原轮调用或已经关闭")
        record = trace.require_tool_decision(command.origin, operation.request_id)
        if record.consumed or record != trace.pending_main_decision:
            raise ConversationOperationConflict("MCP 审批必须属于待结算的原模型步骤")
    if previous is not None:
        if previous.failure is not None and trace.failure != previous.failure:
            raise ConversationOperationConflict("已结算的轮次失败不可改写")
        if previous.timing != trace.timing:
            clock = previous.timing
            finished = trace.timing
            if (clock is None or finished is None or finished.clock_id != clock.clock_id
                    or finished.started_ns != clock.started_ns or clock.elapsed_ms is not None
                    or previous.final_message is not None or trace.final_message is None):
                raise ConversationOperationConflict("轮次计时只可在首次提交最终答复时结算")
        validate_decision_extension(previous, trace)
        trace.validate_model_step_transition(previous)
        validate_workspace_progress(previous.workspace_changes, trace.workspace_changes)
        validate_accepted_tool_requests(previous, trace)
        if trace.mcp_write_dispatches[:len(previous.mcp_write_dispatches)] != previous.mcp_write_dispatches:
            raise ConversationOperationConflict("MCP 写入派发记录不可改写")
