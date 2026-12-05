"""Read contracts for committed Web session changes."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from functools import partial
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId, TurnId

from personal_agent.application.artifacts.models import ArtifactResourceItem

from ..artifact_sources import delivery_resource_items
from ..models import ActionObservation, ArtifactSourceInput, ConversationTurnDisposition, ConversationWorkingPlan, InteractionTrace
from ..session_goal import SessionGoalView
from ..session_inbox import DeliveryStatus, SessionInputReceipt
from ..session_model import SessionModelChange
from ..session_goal import GoalRoundSource
from ..task_identity import is_task_origin
from .activity import ActivityChange, TurnActivity, TurnActivityFacts
from .visible_messages import MessageSlot, VisibleMessage
from ..workspace_changes import WorkspaceChangeConfirmation


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


TaskTurnPhase = Literal["started", "waiting", "delivered"]


class TurnChange(_Record):
    kind: Literal["turn"] = "turn"
    turn_id: TurnId
    revision: int
    number: int
    started: bool = False
    closed_steps: tuple[int, ...] = ()
    waiting: bool = False
    deferred_closed: bool = False
    job_origin: TurnId | None = None
    job_deliveries: tuple[str, ...] = ()
    task_origin: TurnId | None = None
    task_phase: TaskTurnPhase | None = None
    message_slots: tuple[MessageSlot, ...] = ()


class InputChange(_Record):
    kind: Literal["input"] = "input"
    client_request_id: str
    sequence: int
    mode: Literal["steer", "followup"]
    state: DeliveryStatus
    target_turn_id: TurnId | None = None
    bound_turn_id: TurnId | None = None
    after_step: int | None = None
    reason: str | None = None


class GoalChange(_Record):
    kind: Literal["goal"] = "goal"
    version: int
    rounds_started: int = 0
    operation: str


class DeferredChange(_Record):
    kind: Literal["job", "activation"] = "job"
    origin_turn_id: TurnId
    delivery_id: str
    state: Literal["received", "claimed"]
    turn_id: TurnId | None = None
    step_no: int | None = None
    revision: int | None = None


Change = Annotated[
    TurnChange | InputChange | GoalChange | DeferredChange | ActivityChange | SessionModelChange,
    Field(discriminator="kind"),
]


class SessionCommit(_Record):
    seq: int
    items: tuple[Change, ...]


@dataclass(frozen=True, slots=True)
class TurnObservationFact:
    trace: InteractionTrace
    number: int
    waiting: bool
    deferred_closed: bool
    messages: tuple[VisibleMessage, ...] = ()


@dataclass(frozen=True, slots=True)
class SessionObservationRead:
    through: int
    commits: tuple[SessionCommit, ...]
    turns: tuple[TurnObservationFact, ...]
    inputs: tuple[SessionInputReceipt, ...]
    goal: SessionGoalView | None
    goal_changed: bool = False
    reset: bool = False


class ObservedTurn(_Record):
    turn_id: TurnId
    job_result_origin_turn_id: TurnId | None = None
    goal_round: GoalRoundSource | None = None
    pending_plan: ConversationWorkingPlan | None = None
    pending_confirmation: WorkspaceChangeConfirmation | None = None
    messages: tuple[VisibleMessage, ...]
    input_artifacts: tuple[ArtifactResourceItem, ...] = ()
    resources: tuple[ArtifactResourceItem, ...] = ()
    disposition: ConversationTurnDisposition | Literal["pending"]
    activity: TurnActivity
    number: int
    revision: int
    closed_steps: tuple[int, ...]
    working_plan: ConversationWorkingPlan | None = None
    task_origin: bool = False

    @property
    def active_reply(self) -> VisibleMessage | None:
        """Select the current reply for request/response consumers of the observed turn."""
        if self.disposition == "pending":
            return None
        kinds = ("progress", "waiting") if self.disposition == "waiting_results" else ("answer", "notice")
        return next((item for item in reversed(self.messages) if item.kind in kinds), None)


class ArtifactItemReader(Protocol):
    def __call__(self, resource_ref: ResourceRef, *, principal: AuthenticatedPrincipal,
                 owner: AuthenticatedPrincipal) -> ArtifactResourceItem: ...


def project_observed_turn(fact: TurnObservationFact, *, read_artifact: ArtifactItemReader) -> ObservedTurn:
    """Project a pinned turn without entering execution, recovery or delivery verification."""
    trace = fact.trace
    activity = TurnActivityFacts(trace, fact.waiting, fact.deferred_closed)
    pending = activity.workspace_approval
    receipt = trace.workspace_changes[-1].receipt if trace.workspace_changes else None
    plan = activity.plan_review
    resources = ()
    if (pending is None and (receipt is None or receipt.status == "applied")
            and (trace.final_message is not None or (plan is None and fact.deferred_closed))):
        notices = tuple(notice for item in trace.inputs if isinstance(item, ActionObservation)
                        for notice in (item.deferred_notice, item.job_output_notice) if notice is not None)
        resources = delivery_resource_items(trace.principal, notices,
            partial(read_artifact, principal=trace.principal, owner=trace.principal))
    input_refs = set(trace.input_artifact_refs)
    return ObservedTurn(
        turn_id=trace.turn_id, number=fact.number, revision=trace.revision, task_origin=is_task_origin(trace),
        goal_round=trace.goal_round, job_result_origin_turn_id=trace.job_result.origin.turn_id if trace.job_result else None,
        pending_plan=plan.working_plan_snapshot if plan else None,
        working_plan=plan.working_plan_snapshot if plan else trace.working_plan,
        pending_confirmation=(WorkspaceChangeConfirmation(command_digest=pending.command.digest,
                              changes=pending.command.arguments.changes) if pending else None),
        disposition=activity.disposition, activity=activity.view(), messages=fact.messages, resources=resources,
        closed_steps=tuple(item.step_no for item in trace.model_decisions if item.step_no is not None and item.consumed),
        input_artifacts=tuple(item.resource for item in trace.inputs if isinstance(item, ArtifactSourceInput)
                             and item.resource.resource_ref in input_refs and item.resource.resource_ref.owner == trace.principal),
    )


class ObservationSnapshot(_Record):
    session_id: SessionId
    as_of_seq: int
    cursor: str
    turns: tuple[ObservedTurn, ...]
    inputs: tuple[SessionInputReceipt, ...]
    goal: SessionGoalView
    reset: bool = False


class ObservationChanges(_Record):
    session_id: SessionId
    after_seq: int
    through_seq: int
    cursor: str
    items: tuple[SessionCommit, ...]
    turns: tuple[ObservedTurn, ...]
    inputs: tuple[SessionInputReceipt, ...]
    goal: SessionGoalView | None = None


class ObservationCursorError(ValueError):
    pass


class ObservationCursors(Protocol):
    def encode(self, principal: AuthenticatedPrincipal, session_id: SessionId, seq: int) -> str: ...
    def decode(self, principal: AuthenticatedPrincipal, session_id: SessionId, token: str) -> int: ...
    def encode_task(self, task: ParentTaskBinding, position: tuple[int, int, int, int]) -> str: ...
    def decode_task(self, task: ParentTaskBinding, token: str) -> tuple[int, int, int, int]: ...


class SessionObservationPort(Protocol):
    def read(self, principal: AuthenticatedPrincipal, session_id: SessionId, after: int | None) -> SessionObservationRead: ...
    def history(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> tuple[TurnObservationFact, ...]: ...
    def subscribe(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                  hint: Callable[[], None]) -> AbstractContextManager[None]: ...


class SessionObservation:
    def __init__(self, storage: SessionObservationPort, *, cursors: ObservationCursors,
                 project: Callable[[TurnObservationFact], ObservedTurn]):
        self._storage = storage
        self._project = project
        self._cursors = cursors

    def subscribe(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                  hint: Callable[[], None]) -> AbstractContextManager[None]:
        return self._storage.subscribe(principal, session_id, hint)

    def beginning(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> str:
        return self._cursors.encode(principal, session_id, 0)

    def history(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> tuple[ObservedTurn, ...]:
        return tuple(self._project(fact) for fact in self._storage.history(principal, session_id))

    def frame(self, principal: AuthenticatedPrincipal, session_id: SessionId,
              cursor: str | None) -> ObservationSnapshot | ObservationChanges | None:
        after = self._cursors.decode(principal, session_id, cursor) if cursor is not None else None
        view = self._storage.read(principal, session_id, after)
        if after is not None and view.through == after and not view.reset:
            return None
        current = self._cursors.encode(principal, session_id, view.through)
        turns = tuple(self._project(fact) for fact in view.turns)
        if after is None or view.reset:
            return ObservationSnapshot(session_id=session_id, as_of_seq=view.through, cursor=current,
                turns=turns, inputs=view.inputs, goal=view.goal or SessionGoalView(goal=None), reset=view.reset)
        return ObservationChanges(session_id=session_id, after_seq=after, through_seq=view.through, cursor=current,
            items=view.commits, turns=turns, inputs=view.inputs, goal=view.goal if view.goal_changed else None)
