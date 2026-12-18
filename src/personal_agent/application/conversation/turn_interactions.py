"""Arbitrate waiting turns, user replies and cancellations."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from personal_agent.kernel.contracts.scope import ExecutionScope

from .approvals import ApprovalClosure, ApprovalDecisionReceipt, apply_approval_decision
from .budget import deadline_elapsed
from personal_agent.plugins.core.session_data.deferred_journal import DeferredTurnTransaction
from .errors import ConversationFailureDetail, ConversationOperationConflict, ConversationOperationNotFound
from personal_agent.plugins.core.session_data.journal import SessionPersistence
from .models import ConversationAnswerSegment, DecisionFeedback, FinalMessage, InteractionTrace, ToolCallInterval
from .user_questions import ClarificationReply, QuestionClosure
from .workspace_changes import WORKSPACE_CHANGES, WorkspaceChangeReceipt


class TurnInteractions:
    def __init__(self, persistence: SessionPersistence) -> None:
        self._store = persistence

    def stop_waiting_turn(self, scope: ExecutionScope) -> InteractionTrace:
        # The storage write is the arbitration boundary with recording a dispatch permit.
        # A host's long-lived run lease does not exclude this short transaction.
        with self._store.turn(scope.turn_id, write=True) as turn:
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
        with self._store.turn(trace.turn_id, write=True) as turn:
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
        with self._store.turn(trace.turn_id, write=True) as turn:
            self._refresh_question(turn, can_ask)
            return turn.trace

    def answer_question(self, scope: ExecutionScope, reply: ClarificationReply, *,
                        can_ask: Callable[[InteractionTrace], bool]) -> ClarificationReply:
        with self._store.turn(scope.turn_id, write=True) as turn:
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

    def close_unavailable_plan_review(self, trace: InteractionTrace, *, channel_available: bool) -> bool:
        with self._store.turn(trace.turn_id, write=True) as turn:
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

    def decide_approval(self, scope: ExecutionScope, reply: ApprovalDecisionReceipt, *,
                        available: Callable[[InteractionTrace], bool]) -> ApprovalDecisionReceipt:
        """A short storage transaction arbitrates votes independently of the execution lease."""
        with self._store.turn(scope.turn_id, write=True) as turn:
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
