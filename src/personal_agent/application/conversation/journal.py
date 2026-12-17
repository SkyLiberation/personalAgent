"""Conversation execution facts and their durable snapshot projection."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from threading import RLock

from pydantic import TypeAdapter, ValidationError

from personal_agent.application.bash_execution.models import canonical_digest
from personal_agent.capabilities.contracts.model import ModelSelection
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, TurnId
from personal_agent.kernel.contracts.tool import AgentPreset

from .deferred_journal import DeferredConversationJournal, DeferredTurnTransaction
from .deferred_results import DeferredTurnState
from .budget import deadline_elapsed
from .injected_context import ContextDelivery, InjectedContext, MemoryContextInbox, eligible
from .errors import ConversationFailureDetail, ConversationOperationConflict, ConversationOperationNotFound, ConversationSteeringPending
from .journal_lock import exclusive_run_lock
from .session_events import TurnSubscriptions
from .model_history import validate_decision_extension
from .observation.activity import TurnActivityFacts
from .models import (
    ConversationAnswerSegment, ConversationMessage, ConversationSessionSummary, FinalMessage, InteractionTrace,
    DecisionFeedback, DelegatedTurnSource, SessionId, StepModelBinding, ToolCallInterval, TurnSteering, TurnSteeringRequest,
)
from .plan_mode import PlanModeState, PlanReviewResolution, PlanReviewVote, direct_user_task, user_task
from .session_inbox import (
    FollowupInput, MemorySessionInbox, PendingWebTurn, SessionInput, SessionInputConflict, SessionInputReceipt,
    SteerInput, check_followup_claim, submitted_turn_id,
)
from .tool_observation import ActionObservation
from .tool_admission import validate_accepted_tool_requests
from .approvals import ApprovalClosure, ApprovalDecisionReceipt, apply_approval_decision
from .mcp_approvals import validate_mcp_approval_progress
from .workspace_changes import WORKSPACE_CHANGES, WorkspaceChangeReceipt, validate_workspace_progress
from .user_questions import ClarificationReply, QuestionClosure, validate_question_progress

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
    if trace.pending_question is not None or trace.awaiting_approval or trace.pending_plan_review is not None:
        return trace.run_deadline_at.timestamp() if trace.run_deadline_at is not None else None
    plan = trace.pending_model_retry
    if plan is not None:
        return min(plan.retry_at, trace.run_deadline_at or plan.retry_at).timestamp()
    if trace.pending_main_decision is not None or trace.preparing_model_step is not None:
        return 0.0
    return None


class InMemoryInteractionJournal(DeferredConversationJournal):
    """Store and validate ordered conversation revisions."""

    def __init__(self) -> None:
        self.subscriptions = TurnSubscriptions()
        self._traces: dict[str, InteractionTrace] = {}
        self._lock = RLock()
        self._inbox = MemorySessionInbox()
        self._context_inbox = MemoryContextInbox()
        self._deferred_states: dict[str, DeferredTurnState] = {}

    def exclusive_run(self, run_ref: str):
        validate_turn_ref(run_ref)
        return exclusive_run_lock(f"memory:{id(self)}:{run_ref}", None)

    def exclusive_session(self, *, principal: AuthenticatedPrincipal, session_id: SessionId):
        key = session_lock_key(principal, session_id)
        return exclusive_run_lock(f"memory:{id(self)}:conversation:{key}", None)

    def put(
        self, trace: InteractionTrace, *, expected_revision: int | None = None
    ) -> None:
        with self.exclusive_run(trace.turn_id), self._deferred_turn(trace.turn_id, write=True) as turn:
            turn.trace = trace
            turn.expected_revision = expected_revision

    def stop_waiting_turn(self, scope: ExecutionScope) -> InteractionTrace:
        # The storage write is the arbitration boundary with recording a dispatch permit.
        # A host's long-lived run lease does not exclude this short transaction.
        with self._deferred_turn(scope.turn_id, write=True) as turn:
            trace = turn.trace
            if trace is None or (trace.principal, trace.session_id, trace.source_platform) != (
                    scope.principal, scope.session_id, "web") or trace.session_id.startswith("child_"):
                raise ConversationOperationNotFound("会话轮次不存在")
            if trace.failure is not None and trace.failure.reason_code == "turn_stopped":
                return trace
            if trace.awaiting_approval:
                self._close_approval(turn, "cancelled")
                return turn.trace
            if trace.pending_model_retry is None and trace.pending_question is None:
                raise ConversationOperationConflict("本轮没有待答问题或可停止的模型重试")
            if (trace.has_unsettled_commands or trace.has_unsettled_mcp_writes
                    or any(item.receipt is None or item.receipt.status == "unknown" for item in trace.workspace_changes)):
                raise ConversationOperationConflict("请先处理本轮未结算的执行结果")
            if trace.pending_question is not None:
                self._close_question(turn, "cancelled")
                return turn.trace
            turn.trace = trace.with_failure(ConversationFailureDetail(message="用户已停止本轮模型重试。",
                reason_code="turn_stopped", failure_stage="application_runtime"))
            turn.expected_revision = trace.revision
            return turn.trace

    def ready_model_retry_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]:
        now = datetime.now(UTC).timestamp()
        with self._lock:
            return tuple(dict.fromkeys((trace.principal, trace.session_id) for trace in self._traces.values()
                if (ready_at := model_work_ready_at(trace)) is not None and ready_at <= now))

    def _result_turn_open(self, key: TurnId) -> bool:
        result = self._traces.get(key)
        return result is not None and result.job_result is not None and result.final_message is None

    def _goal_job_source(self, trace: InteractionTrace | None) -> DeferredTurnTransaction | None:
        if trace is None or trace.goal_job_origin is None:
            return None
        key = trace.goal_job_origin.turn_id
        source = self._traces.get(key)
        if source is None:
            raise ConversationOperationConflict("Goal 的作业来源不存在")
        return DeferredTurnTransaction(source, self._deferred_states.get(key, DeferredTurnState()))

    @contextmanager
    def _deferred_turn(self, turn_id: TurnId, *, write: bool = False) -> Iterator[DeferredTurnTransaction]:
        validate_turn_ref(turn_id)
        with self._lock:
            previous = self._traces.get(turn_id)
            origin_id = previous.job_result.origin.turn_id if previous is not None and previous.job_result else turn_id
            origin = self._traces.get(origin_id) if origin_id != turn_id else None
            state = self._deferred_states.get(origin_id, DeferredTurnState())
            source = self._goal_job_source(previous)
            source_state = source.state if source is not None else None
            turn = DeferredTurnTransaction(previous, state, workspace_writer=self._workspace_writer,
                origin=origin, result_turn_open=self._result_turn_open, goal_source=source)
            yield turn
            if not write:
                return
            trace = turn.trace
            if trace is not None and trace != previous:
                if previous is None:
                    queued_input = self._inbox.head(trace.principal, trace.session_id)
                    if (queued_input is not None and queued_input.plan_mode and direct_user_task(trace)
                            and trace.turn_id == submitted_turn_id(trace.principal, trace.session_id, queued_input.client_request_id)):
                        trace = trace.model_copy(update={"plan_mode": PlanModeState.enter(trace.turn_id, "explicit", 0)})
                        turn.trace = trace
                    turn.goal_source = self._goal_job_source(trace)
                self._check_revision(trace, previous, turn.expected_revision)
                queued = self.pending_steering(turn_id)
                claimed = self.check_steering_commit(trace, previous, queued)
                external_sources: dict[TurnId, DeferredTurnTransaction] = {}
                for item in trace.inputs[len(previous.inputs) if previous is not None else 0:]:
                    notice = item.consumed_notice if isinstance(item, ActionObservation) else None
                    if notice is None:
                        continue
                    if turn.consume_local_job_output(notice, trace):
                        continue
                    source_id = notice.parent.turn_id
                    if source_id not in external_sources:
                        external_sources[source_id] = DeferredTurnTransaction(
                            self._traces.get(source_id), self._deferred_states.get(source_id, DeferredTurnState()),
                        )
                    external_sources[source_id].consume_job_output(notice, trace)
                turn.close_after_workspace_rejection()
                turn.check_final(previous)
                turn.check_delivery_inputs(previous)
                context_changes = self._context_inbox.changes(trace, previous)
                if previous is None:
                    self._bind_followup(trace)
                for item in trace.steering[len(previous.steering) if previous is not None else 0:]:
                    self._inbox.settle(trace.principal, trace.session_id, item.client_request_id, "bound",
                                       turn_id=trace.turn_id, step=item.after_step)
                if trace.final_message is not None:
                    for item in queued[claimed:]:
                        self._inbox.settle(trace.principal, trace.session_id, item.client_request_id, "undelivered",
                                           reason="target_closed")
                self._traces[turn_id] = trace
                self._context_inbox.commit(context_changes)
                self._deferred_states.update((key, origin.state) for key, origin in external_sources.items())
            if turn.new_result is not None:
                self._check_revision(turn.new_result, self._traces.get(turn.new_result.turn_id), None)
                self._bind_followup(turn.new_result)
                self._traces[turn.new_result.turn_id] = turn.new_result
            if turn.state != state:
                self._deferred_states[origin_id] = turn.state
            if source is not None and source.state != source_state:
                self._deferred_states[source.trace.turn_id] = source.state
            if self.subscriptions and trace is not None and TurnActivityFacts.from_committed(trace, turn.state).terminal is not None:
                self.subscriptions.release(trace.turn_scope)

    def ready_deferred_turns(self, *, principal: AuthenticatedPrincipal | None = None,
                             session_id: SessionId | None = None) -> tuple[ParentTaskBinding, ...]:
        now = datetime.now(UTC)
        with self._lock:
            return tuple(parent for turn_id, trace in self._traces.items()
                         if turn_id in self._deferred_states or trace.goal_job_origin is not None
                         for parent in DeferredTurnTransaction(trace, self._deferred_states.get(turn_id, DeferredTurnState()),
                             result_turn_open=self._result_turn_open, goal_source=self._goal_job_source(trace)).ready_parents(now)
                         if (principal is None or parent.principal == principal)
                         and (session_id is None or parent.session_id == session_id))

    def _workspace_writer(self, output_path: str) -> str | None:
        for turn_id, state in self._deferred_states.items():
            writer = state.active_writer_for(output_path, turn_finished=self._traces[turn_id].final_message is not None)
            if writer is not None:
                return writer
        return None

    @staticmethod
    def input_blocker(trace: InteractionTrace, state: DeferredTurnState | None) -> str | None:
        if trace.pending_question is not None:
            return "question_required"
        if trace.pending_mcp_approval is not None:
            return "confirmation_required"
        if trace.pending_plan_review is not None or any(item.receipt is None for item in trace.workspace_changes):
            return "confirmation_required"
        if any(item.receipt.status == "unknown" for item in trace.workspace_changes):
            return "unknown_execution"
        mcp_writes = {dispatch.action_id for dispatch in trace.mcp_write_dispatches}
        if any(getattr(item, "status", None) == "unknown" and getattr(item, "action_id", None) in mcp_writes
               for item in trace.inputs):
            return "unknown_execution"
        if trace.workspace_changes and trace.workspace_changes[-1].receipt.status in {"rejected", "blocked"}:
            return "unknown_execution" if trace.has_unsettled_commands else None
        if trace.final_message is None:
            return "waiting_results" if state is not None and state.waiting is not None else "running"
        return "unknown_execution" if trace.has_unsettled_commands else None

    @classmethod
    def ensure_steering_open(cls, trace: InteractionTrace, state: DeferredTurnState | None) -> None:
        if (trace.source_platform != "web" or trace.job_result is not None or trace.final_message is not None
                or trace.execution_restrictions or deadline_elapsed(trace.run_deadline_at)
                or cls.input_blocker(trace, state) not in {"running", "waiting_results"}
                or any(item.receipt_unknown for item in trace.accepted_tool_requests)):
            raise SessionInputConflict("target_closed", trace.turn_id)

    def _bind_followup(self, trace: InteractionTrace) -> None:
        if isinstance(trace.input_source, DelegatedTurnSource):
            return
        first = self.pending_followup(trace.principal, trace.session_id)
        check_followup_claim(trace, first)
        if first is None:
            return
        self._inbox.settle(trace.principal, trace.session_id, first.client_request_id, "bound", turn_id=trace.turn_id)

    def pending_followup(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> PendingWebTurn | None:
        with self._lock:
            item = self._inbox.head(principal, session_id)
            if item is None:
                return None
            return PendingWebTurn(turn_id=submitted_turn_id(principal, session_id, item.client_request_id),
                principal=principal, session_id=session_id, client_request_id=item.client_request_id,
                message=ConversationMessage(role="user", content=item.text), create_session=item.create_session,
                agent_binding=self._inbox.read(principal, session_id, item.client_request_id).binding,
                input_artifact_refs=item.input_artifact_refs)

    def pending_followup_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]:
        with self._lock:
            return tuple((owner, session) for owner, session in self._inbox.sessions()
                         if any(record.pending is not None or (record.receipt.mode == "followup"
                                and record.receipt.bound_turn_id is not None
                                and self._traces[record.receipt.bound_turn_id].final_message is None)
                                for record in self._inbox.rows(owner, session)))

    def is_bound_followup(self, turn_id: TurnId) -> bool:
        with self._lock:
            trace = self._traces.get(turn_id)
            return trace is not None and any(item.receipt.mode == "followup" and item.receipt.bound_turn_id == turn_id
                                             for item in self._inbox.rows(trace.principal, trace.session_id))

    def _input_receipt(self, principal: AuthenticatedPrincipal, session_id: SessionId, item: SessionInputReceipt):
        if item.bound_turn_id is not None:
            trace = self._traces[item.bound_turn_id]
            text = (trace.messages[-1].content if item.mode == "followup"
                    else next(part.text for part in trace.steering if part.client_request_id == item.client_request_id))
            return item.model_copy(update={"text": text,
                "input_artifact_refs": trace.input_artifact_refs if item.mode == "followup" else ()})
        if item.state == "queued" and item.mode == "followup":
            tail = self.last_turn(principal=principal, session_id=session_id)
            reason = self.input_blocker(tail, self._deferred_states.get(tail.turn_id)) if tail else None
            if reason is not None:
                return item.model_copy(update={"reason": reason, "blocked_by_turn_id": tail.turn_id})
            if self._inbox.head(principal, session_id).client_request_id != item.client_request_id:
                return item.model_copy(update={"reason": "earlier_input"})
        return item

    def submit_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, item: SessionInput,
                             *, binding: AgentPreset, goal_session_exists: bool = False) -> SessionInputReceipt:
        with self._lock:
            existing = self.session_input(principal, session_id, item.client_request_id, replay=item)
            if existing is not None:
                return existing
            tail = self.last_turn(principal=principal, session_id=session_id)
            if isinstance(item, FollowupInput):
                exists = tail is not None or goal_session_exists or any(
                    isinstance(row.pending, FollowupInput) and row.pending.create_session
                    for row in self._inbox.rows(principal, session_id))
                if item.create_session and exists:
                    raise SessionInputConflict("session_exists")
                if not item.create_session and not exists:
                    raise ConversationOperationNotFound("会话不存在")
            else:
                target = self._traces.get(item.target_turn_id)
                if target is None or (target.principal, target.session_id) != (principal, session_id):
                    raise ConversationOperationNotFound("轮次不存在")
                if target != tail:
                    raise SessionInputConflict("target_closed", target.turn_id)
                state = self._deferred_states.get(target.turn_id)
                self.ensure_steering_open(target, state)
            source = tail or self.pending_followup(principal, session_id)
            if source is not None and source.agent_binding != binding:
                raise ConversationOperationConflict("会话预设已变化")
            receipt = self._inbox.append(principal, session_id, item, binding)
            return self._input_receipt(principal, session_id, receipt)

    def session_inputs(self, principal: AuthenticatedPrincipal, session_id: SessionId, *, after: int = 0,
                       limit: int = 100, goal_session_exists: bool = False) -> tuple[SessionInputReceipt, ...]:
        with self._lock:
            rows = self._inbox.rows(principal, session_id)
            if not rows and not goal_session_exists and self.last_turn(principal=principal, session_id=session_id) is None:
                raise ConversationOperationNotFound("会话不存在")
            return tuple(self._input_receipt(principal, session_id, row.receipt)
                         for row in rows if row.receipt.sequence > after)[:limit]

    def session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str,
                      *, replay: SessionInput | None = None) -> SessionInputReceipt | None:
        with self._lock:
            item = self._inbox.read(principal, session_id, request_id, replay)
            return self._input_receipt(principal, session_id, item.receipt) if item is not None else None

    def withdraw_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                               request_id: str) -> SessionInputReceipt:
        with self._lock:
            return self._inbox.settle(principal, session_id, request_id, "withdrawn")

    def reject_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                             request_id: str, reason: str) -> None:
        with self._lock:
            item = self._inbox.read(principal, session_id, request_id)
            if item is not None and item.pending is not None:
                self._inbox.settle(principal, session_id, request_id, "undelivered", reason=reason)

    def pending_steering(self, run_ref: str) -> tuple[TurnSteeringRequest, ...]:
        with self._lock:
            trace = self._traces.get(run_ref)
            if trace is None:
                return ()
            return tuple(TurnSteeringRequest(client_request_id=item.pending.client_request_id, text=item.pending.text)
                         for item in self._inbox.rows(trace.principal, trace.session_id)
                         if isinstance(item.pending, SteerInput) and item.pending.target_turn_id == run_ref)

    def pending_context(self, trace: InteractionTrace) -> tuple[InjectedContext, ...]:
        with self._lock:
            return self._context_inbox.pending(trace)

    def inject_context(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                       fact: InjectedContext, *, goal_session_exists: bool = False) -> ContextDelivery:
        with self._lock:
            if fact.target_turn_id is not None:
                trace = self._traces.get(fact.target_turn_id)
                if trace is None or (trace.principal, trace.session_id) != (principal, session_id):
                    raise ConversationOperationNotFound("轮次不存在")
                closed = not eligible(trace, fact.target_turn_id)
            else:
                if (not goal_session_exists and self.last_turn(principal=principal, session_id=session_id) is None
                        and self._inbox.head(principal, session_id) is None):
                    raise ConversationOperationNotFound("会话不存在")
                closed = False
            return self._context_inbox.submit(principal, session_id, fact, closed=closed)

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
            raise ConversationSteeringPending()
        if claimed and (previous is None or any(item.after_step != previous.current_step_no for item in claimed)):
            raise ConversationOperationConflict("补充指令必须绑定到上一已完成模型步骤")
        if (trace.final_message is not None and trace.final_message.disposition not in {"limitation", "failed"}
                and queued[len(claimed):]):
            raise ConversationSteeringPending()
        return len(claimed)

    @staticmethod
    def _close_approval(turn: DeferredTurnTransaction, reason: ApprovalClosure) -> None:
        trace = turn.trace
        operation = trace.pending_mcp_approval or trace.pending_workspace_approval
        if operation is None:
            return
        message = {"expired": "本轮运行期限已到，审批已关闭，操作未执行。",
                   "cancelled": "用户已停止审批，操作未执行。",
                   "channel_unavailable": "原审批渠道或工作区授权已撤销，操作未执行。"}[reason]
        action_id = operation.command.scope.task_id
        if trace.pending_mcp_approval is not None:
            field, name, origin = "mcp_approvals", operation.command.tool_name, operation.command.origin
            ended = operation.model_copy(update={"closed_reason": reason})
        else:
            field, name, origin = "workspace_changes", WORKSPACE_CHANGES, operation.origin
            ended = operation.model_copy(update={"closed_reason": reason, "receipt": WorkspaceChangeReceipt(
                command_digest=operation.command.digest, status="blocked", outcomes=())})
        record = trace.require_tool_decision(origin, action_id)
        feedback = DecisionFeedback(action_id=action_id, action_name=name, decision_turn=record.step_no,
            reason_code=reason, message=message, disposition="fail_closed").before_dispatch()
        intervals = ToolCallInterval.settle_batch((action_id,), datetime.now(UTC),
                                                  pending={item.call_id: item for item in record.tool_intervals})
        changes = {field: tuple(ended if item == operation else item for item in getattr(trace, field)),
                   "inputs": (*trace.inputs, feedback), "revision": trace.revision + 1,
                   "model_decisions": tuple(item.consume().with_tool_intervals(intervals) if item == record else item
                                            for item in trace.model_decisions)}
        if reason == "cancelled":
            closed = trace.with_failure(ConversationFailureDetail(message=message, reason_code="turn_stopped",
                                                                  failure_stage="application_runtime"))
        else:
            closed = trace.model_copy(update={"final_message": FinalMessage(disposition="limitation",
                segments=(ConversationAnswerSegment(text=message),)),
                "timing": trace.timing.finish() if trace.timing else None})
        turn.trace = closed.model_copy(update=changes)

    def refresh_approval(self, trace: InteractionTrace, *, available: Callable[[InteractionTrace], bool]) -> InteractionTrace:
        with self._deferred_turn(trace.turn_id, write=True) as turn:
            current = turn.trace
            if current.awaiting_approval:
                if deadline_elapsed(current.run_deadline_at):
                    self._close_approval(turn, "expired")
                elif not available(current):
                    self._close_approval(turn, "channel_unavailable")
            return turn.trace

    @staticmethod
    def _close_question(turn: DeferredTurnTransaction, reason: QuestionClosure) -> None:
        trace = turn.trace
        question = trace.pending_question
        updated = question.model_copy(update={"closed_reason": reason})
        changes = {"questions": (*trace.questions[:-1], updated), "revision": trace.revision + 1}
        if reason == "cancelled":
            turn.trace = trace.with_failure(ConversationFailureDetail(message="用户已停止本轮问答。",
                reason_code="turn_stopped", failure_stage="application_runtime")).model_copy(
                    update={"questions": changes["questions"]})
            return
        else:
            changes["final_message"] = FinalMessage(disposition="limitation",
                segments=(ConversationAnswerSegment(text="本轮运行期限已到，问题已关闭。" if reason == "expired"
                    else "原提问渠道已停用，无法继续等待答复。"),))
            changes["timing"] = trace.timing.finish() if trace.timing is not None else None
        turn.trace = trace.model_copy(update=changes)

    def _refresh_question(self, turn: DeferredTurnTransaction, can_ask: Callable[[InteractionTrace], bool]) -> None:
        trace = turn.trace
        if trace.pending_question is None:
            return
        if deadline_elapsed(trace.run_deadline_at):
            self._close_question(turn, "expired")
        elif not can_ask(trace):
            self._close_question(turn, "channel_unavailable")

    def refresh_question(self, trace: InteractionTrace, *, can_ask: Callable[[InteractionTrace], bool]) -> InteractionTrace:
        with self._deferred_turn(trace.turn_id, write=True) as turn:
            self._refresh_question(turn, can_ask)
            return turn.trace

    def answer_question(self, scope: ExecutionScope, reply: ClarificationReply, *,
                        can_ask: Callable[[InteractionTrace], bool]) -> ClarificationReply:
        with self._deferred_turn(scope.turn_id, write=True) as turn:
            trace = turn.trace
            if trace is None or (trace.principal, trace.session_id) != (scope.principal, scope.session_id):
                raise ConversationOperationNotFound("轮次不存在")
            question = next((item for item in trace.questions if item.request_id == reply.request_id), None)
            if question is None:
                raise ConversationOperationNotFound("问题不存在")
            if question.answer == reply.answer:
                return reply
            if trace.pending_question != question:
                raise ConversationOperationConflict("该问题已经答复或关闭")
            self._refresh_question(turn, can_ask)
            if turn.trace.pending_question is not None:
                answered = question.model_copy(update={"answer": reply.answer})
                turn.trace = trace.model_copy(update={"revision": trace.revision + 1,
                    "questions": (*trace.questions[:-1], answered)})
                turn.schedule_continuation()
                return reply
        raise ConversationOperationConflict("该问题已经过期或渠道不可用")

    @staticmethod
    def _prior_plan_review(trace: InteractionTrace | None, scope: ExecutionScope,
                           request_id: str, vote: PlanReviewVote) -> PlanReviewResolution | None:
        if (trace is None or (trace.principal, trace.session_id) != (scope.principal, scope.session_id)
                or not direct_user_task(trace)):
            raise ConversationOperationNotFound("轮次不存在")
        state = trace.plan_mode
        review = next((r for r in state.reviews if r.call_id == request_id), None) if state else None
        if review is None:
            raise ConversationOperationNotFound("计划审阅请求不存在")
        if (review.plan_id, review.revision) != (vote.plan_id, vote.revision):
            raise ConversationOperationConflict("答复与原计划版本不符")
        prior = next((item for item in state.decisions if item.call_id == request_id), None)
        if prior is not None and (prior.decision, prior.feedback) != (vote.decision, vote.feedback):
            raise ConversationOperationConflict("该计划已有决定")
        if prior is None and deadline_elapsed(trace.run_deadline_at):
            raise ConversationOperationConflict("该轮次的计划审阅已到期")
        return prior

    def close_unavailable_plan_review(self, trace: InteractionTrace, *, channel_available: bool) -> bool:
        with self._deferred_turn(trace.turn_id, write=True) as turn:
            current = turn.trace
            if current.pending_plan_review is None:
                return False
            if deadline_elapsed(current.run_deadline_at):
                message = "本轮运行期限已到，计划审阅已关闭。"
            elif not channel_available:
                message = "原计划审阅渠道已停用，本轮结束。"
            else:
                return False
            turn.trace = current.model_copy(update={
                "revision": current.revision + 1,
                "plan_mode": current.plan_mode.model_copy(update={"cancelled": True}),
                "final_message": FinalMessage(disposition="limitation", segments=(ConversationAnswerSegment(text=message),)),
                "timing": current.timing.finish() if current.timing else None,
            })
            return True

    def resolve_plan_review(self, scope: ExecutionScope, request_id: str, vote: PlanReviewVote, *,
                            channel_available: bool) -> PlanReviewResolution:
        if (prior := self._prior_plan_review(self.get(scope.turn_id), scope, request_id, vote)) is not None:
            return prior
        with self._deferred_turn(scope.turn_id, write=True) as turn:
            return self._write_plan_review(turn, scope, request_id, vote, channel_available=channel_available)

    def _write_plan_review(self, turn: DeferredTurnTransaction, scope: ExecutionScope,
                           request_id: str, vote: PlanReviewVote, *, channel_available: bool) -> PlanReviewResolution:
        trace = turn.trace
        if (prior := self._prior_plan_review(trace, scope, request_id, vote)) is not None:
            return prior
        if not channel_available or trace.pending_plan_review is None or trace.plan_mode is None:
            raise ConversationOperationConflict("待审计划的身份或版本已变化")
        state, resolution = trace.plan_mode.resolve(vote)
        changes = {"revision": trace.revision + 1, "plan_mode": state}
        if vote.decision in {"approve", "revise"}:
            turn.schedule_continuation()
        else:
            changes["final_message"] = FinalMessage(disposition="limitation",
                segments=(ConversationAnswerSegment(text="用户已取消规划，本轮结束。"),))
        turn.trace = trace.model_copy(update=changes)
        return resolution

    @staticmethod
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

    @staticmethod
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
        self._check_plan_commit(trace, previous)
        self._check_todo_commit(trace, previous)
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
            or previous.requested_session_creation != trace.requested_session_creation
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
        """Arbitrate shared quota checks and command writes across all affected turns."""
        with self._deferred_turn(scope.turn_id, write=True) as turn:
            trace = turn.trace
            if trace is None or (trace.principal, trace.session_id) != (scope.principal, scope.session_id):
                raise PermissionError("执行记录与当前轮次作用域不符")
            updated = change(trace)
            if updated != trace:
                turn.trace = self._validate_trace_change(updated, trace)
                turn.expected_revision = trace.revision

    def decide_approval(self, scope: ExecutionScope, reply: ApprovalDecisionReceipt, *,
                        available: Callable[[InteractionTrace], bool]) -> ApprovalDecisionReceipt:
        """A short storage transaction arbitrates votes independently of the execution lease."""
        with self._deferred_turn(scope.turn_id, write=True) as turn:
            trace = turn.trace
            if trace is None or (trace.session_id, trace.principal) != (scope.session_id, scope.principal):
                raise ConversationOperationNotFound("审批请求不存在")
            decided = apply_approval_decision(trace, reply)
            if decided is trace:
                return reply
            if deadline_elapsed(trace.run_deadline_at):
                self._close_approval(turn, "expired")
            elif not available(trace):
                self._close_approval(turn, "channel_unavailable")
            else:
                turn.trace = decided
                turn.expected_revision = trace.revision
                turn.schedule_continuation()
                return reply
        raise ConversationOperationConflict("审批已过期或应答入口已关闭")

    def begin_main_step(self, scope: ExecutionScope, default: ModelSelection | None,
                        transport_identity: Callable[[ModelSelection], str] | None = None) -> InteractionTrace:
        def reserve(trace: InteractionTrace) -> InteractionTrace:
            if trace.preparing_model_step is not None or trace.pending_main_decision is not None:
                return trace
            if default is None:
                return trace.reserve_main_step(StepModelBinding())
            if transport_identity is None:
                raise ValueError("session model steps require a transport identity reader")
            return trace.reserve_main_step(StepModelBinding(selection=default, selection_revision=0,
                                                           transport_id=transport_identity(default)))

        return self.update(scope, reserve)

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
