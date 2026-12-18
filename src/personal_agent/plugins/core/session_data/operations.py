"""Session operations that require atomic storage access beyond ordinary revisions."""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal, Protocol

from personal_agent.application.conversation.budget import deadline_elapsed
from personal_agent.application.conversation.deferred_results import DeferredTurnState
from personal_agent.application.conversation.errors import (
    ConversationOperationConflict,
    ConversationSteeringPending,
)
from personal_agent.application.conversation.injected_context import (
    ContextDelivery,
    InjectedContext,
)
from personal_agent.application.conversation.models import (
    InteractionTrace,
    SessionId,
    TurnSteering,
    TurnSteeringRequest,
)
from personal_agent.application.conversation.plan_mode import (
    PlanModeCommand,
    PlanModeSelection,
    PlanReviewResolution,
    PlanReviewVote,
)
from personal_agent.application.conversation.ports import ConversationRevisionStore
from personal_agent.application.conversation.session_inbox import (
    SessionInput,
    SessionInputConflict,
    SessionInputReceipt,
    input_blocker,
)
from personal_agent.capabilities.contracts.model import ModelSelection
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
    TurnId,
)
from personal_agent.kernel.contracts.tool import AgentPreset


class StepReservations(Protocol):
    def begin_main_step(self, scope: ExecutionScope, default: ModelSelection | None,
                        transport_identity: Callable[[ModelSelection], str] | None = None) -> InteractionTrace: ...


class PlanModeStore(Protocol):
    def request_plan_mode(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                          command: PlanModeCommand) -> PlanModeSelection: ...

    def resolve_plan_review(self, scope: ExecutionScope, request_id: str, vote: PlanReviewVote, *,
                            channel_available: bool) -> PlanReviewResolution: ...

    def ready_plan_mode_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]: ...

    def has_queued_plan_mode(self, trace: InteractionTrace) -> bool: ...

    def settle_queued_plan_cancellation(self, trace: InteractionTrace) -> bool: ...


class SessionInputs(Protocol):
    def inject_context(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                       fact: InjectedContext, *, goal_session_exists: bool = False) -> ContextDelivery: ...

    def has_pending_team_message(self, turn_id: TurnId) -> bool: ...

    def pending_context(self, trace: InteractionTrace) -> tuple[InjectedContext, ...]: ...

    def submit_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, item: SessionInput,
                             *, binding: AgentPreset, goal_session_exists: bool = False) -> SessionInputReceipt: ...

    def withdraw_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                               request_id: str) -> SessionInputReceipt: ...

    def reject_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                             request_id: str, reason: str) -> None: ...

    def pending_followup_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]: ...

    def is_bound_followup(self, turn_id: TurnId) -> bool: ...

    def pending_steering(self, run_ref: str) -> tuple[TurnSteeringRequest, ...]: ...


class SessionRecoverySource(Protocol):
    def ready_model_retry_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]: ...

    def waiting_interaction_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId, Literal["question", "plan-review", "approval", "workspace-approval"]], ...]: ...

    def ready_deferred_turns(self, *, principal: AuthenticatedPrincipal | None = None,
                             session_id: SessionId | None = None) -> tuple[ParentTaskBinding, ...]: ...


def ensure_steering_open(trace: InteractionTrace, state: DeferredTurnState | None) -> None:
    if (trace.source_platform != "web" or trace.job_result is not None or trace.final_message is not None
            or trace.execution_restrictions or deadline_elapsed(trace.run_deadline_at)
            or input_blocker(trace, state) not in {"running", "waiting_results"}
            or any(item.receipt_unknown for item in trace.accepted_tool_requests)):
        raise SessionInputConflict("target_closed", trace.turn_id)


def claim_steering(scope: ExecutionScope, inputs: SessionInputs, journal: ConversationRevisionStore) -> InteractionTrace:
    pending = inputs.pending_steering(scope.turn_id)
    if not pending:
        return journal.get(scope.turn_id)
    return journal.update(scope, lambda trace: trace.model_copy(update={
        "revision": trace.revision + 1,
        "steering": (*trace.steering, *(TurnSteering(
            **request.model_dump(), after_step=trace.current_step_no,
        ) for request in pending)),
    }))


def check_steering_commit(trace: InteractionTrace, previous: InteractionTrace | None,
                          queued: tuple[TurnSteeringRequest, ...]) -> int:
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
