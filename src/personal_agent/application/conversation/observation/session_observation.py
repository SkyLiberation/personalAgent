"""Read contracts for committed Web session changes."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from functools import partial
from typing import Literal, Protocol

from pydantic import AwareDatetime, BaseModel, ConfigDict

from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId, TurnId

from personal_agent.application.artifacts.models import ArtifactResourceItem
from personal_agent.application.workspace.sandbox import SandboxSelection

from ..artifact_sources import delivery_resource_items
from ..errors import ConversationFailureDetail
from ..models import ActionObservation, ArtifactSourceInput, ConversationTurnDisposition, InteractionTrace
from ..plan_mode import PlanModeSelection, PlanReview, PlanReviewResolution
from ..session_goal import SessionGoalView
from ..session_inbox import SessionInputReceipt
from ..session_goal import GoalRoundSource
from ..task_identity import is_task_origin
from ..todo import TodoSnapshot
from .activity import TurnActivity, TurnActivityFacts
from personal_agent.plugins.session.session_projection.replay import CommitWindow, ProjectionLog
from personal_agent.plugins.core.session_data.commits import GoalChange, InputChange, PublicChange, SessionCommit, TurnChange
from .visible_messages import VisibleMessage
from ..interaction_views import PendingInteraction


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


@dataclass(frozen=True, slots=True)
class TurnObservationFact:
    trace: InteractionTrace
    number: int
    waiting: bool
    deferred_closed: bool
    messages: tuple[VisibleMessage, ...] = ()


@dataclass(frozen=True, slots=True)
class IdleSessionFact:
    sequence: int
    tail: TurnObservationFact | None


class SessionIdle(_Record):
    session_id: SessionId
    sequence: int
    turn_id: TurnId | None
    disposition: ConversationTurnDisposition | None
    answer: str


@dataclass(frozen=True, slots=True)
class SessionObservationRead:
    through: int
    commits: tuple[SessionCommit, ...]
    turns: tuple[TurnObservationFact, ...]
    inputs: tuple[SessionInputReceipt, ...]
    goal: SessionGoalView | None
    goal_changed: bool = False
    reset: bool = False
    plan_selection: PlanModeSelection | None = None
    plan_selection_changed: bool = False
    sandbox_mode: SandboxSelection | None = None


class ModelRetryView(_Record):
    retry_at: AwareDatetime


class PlanModeView(_Record):
    plan_id: str
    phase: Literal["planning", "review", "approved", "cancelled"]
    reviews: tuple[PlanReview, ...] = ()
    decisions: tuple[PlanReviewResolution, ...] = ()


def visible_plan_mode(trace: InteractionTrace) -> PlanModeView | None:
    mode = trace.plan_mode
    if mode is None:
        return None
    closed_steps = {step.step_no for step in trace.settled_steps}
    reviews = tuple(review for review in mode.reviews if review.step_no in closed_steps)
    published_revisions = {review.revision for review in reviews}
    decisions = tuple(item for item in mode.decisions if item.revision in published_revisions)
    phase = "planning" if mode.phase == "review" and trace.pending_plan_review is None else mode.phase
    return PlanModeView(plan_id=mode.plan_id, phase=phase, reviews=reviews, decisions=decisions)


class ObservedTurn(_Record):
    turn_id: TurnId
    job_result_origin_turn_id: TurnId | None = None
    goal_round: GoalRoundSource | None = None
    pending_interaction: PendingInteraction | None = None
    plan_mode: PlanModeView | None = None
    messages: tuple[VisibleMessage, ...]
    input_artifacts: tuple[ArtifactResourceItem, ...] = ()
    resources: tuple[ArtifactResourceItem, ...] = ()
    disposition: ConversationTurnDisposition | Literal["pending"]
    activity: TurnActivity
    number: int
    revision: int
    closed_steps: tuple[int, ...]
    todo: TodoSnapshot | None = None
    task_origin: bool = False
    model_retry: ModelRetryView | None = None
    failure: ConversationFailureDetail | None = None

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


def project_observed_turn(
    fact: TurnObservationFact, *, read_artifact: ArtifactItemReader,
    read_todo: Callable[[InteractionTrace], TodoSnapshot | None],
) -> ObservedTurn:
    """Project a pinned turn without entering execution, recovery or delivery verification."""
    trace = fact.trace
    activity = TurnActivityFacts(trace, fact.waiting, fact.deferred_closed)
    pending = activity.pending_interaction
    receipt = trace.workspace_changes[-1].receipt if trace.workspace_changes else None
    resources = ()
    if (pending is None and (receipt is None or receipt.status == "applied")
            and (trace.final_message is not None or fact.deferred_closed)):
        notices = tuple(notice for item in trace.inputs if isinstance(item, ActionObservation)
                        for notice in (item.deferred_notice, item.consumed_notice) if notice is not None)
        resources = delivery_resource_items(trace.principal, notices,
            partial(read_artifact, principal=trace.principal, owner=trace.principal))
    attachment_refs = set(trace.input_artifact_refs)
    return ObservedTurn(
        turn_id=trace.turn_id, number=fact.number, revision=trace.revision, task_origin=is_task_origin(trace),
        goal_round=trace.goal_round, job_result_origin_turn_id=trace.job_result.origin.turn_id if trace.job_result else None,
        pending_interaction=pending,
        plan_mode=visible_plan_mode(trace),
        todo=read_todo(trace),
        disposition=activity.disposition, activity=activity.view(), messages=fact.messages, resources=resources,
        closed_steps=tuple(item.step_no for item in trace.settled_steps),
        model_retry=ModelRetryView(retry_at=trace.pending_model_retry.retry_at) if trace.pending_model_retry else None,
        failure=trace.failure,
        input_artifacts=tuple(item.resource for item in trace.inputs if isinstance(item, ArtifactSourceInput)
                             and item.resource.resource_ref in attachment_refs and item.resource.resource_ref.owner == trace.principal),
    )


class ObservationSnapshot(_Record):
    session_id: SessionId
    as_of_seq: int
    cursor: str
    turns: tuple[ObservedTurn, ...]
    inputs: tuple[SessionInputReceipt, ...]
    goal: SessionGoalView
    plan_selection: PlanModeSelection | None = None
    sandbox_mode: SandboxSelection | None = None
    reset: bool = False


class ObservedCommit(_Record):
    seq: int
    items: tuple[PublicChange, ...]

    @classmethod
    def project(cls, commit: SessionCommit) -> "ObservedCommit":
        # Preserve the cursor even when all items belong to a private extension.
        return cls(seq=commit.seq, items=commit.public_items)


class ObservationChanges(_Record):
    session_id: SessionId
    after_seq: int
    through_seq: int
    cursor: str
    items: tuple[ObservedCommit, ...]
    turns: tuple[ObservedTurn, ...]
    inputs: tuple[SessionInputReceipt, ...]
    goal: SessionGoalView | None = None
    plan_selection: PlanModeSelection | None = None
    plan_selection_changed: bool = False
    sandbox_mode: SandboxSelection | None = None


class ObservationCursorError(ValueError):
    pass


class ObservationCursors(Protocol):
    def encode(self, principal: AuthenticatedPrincipal, session_id: SessionId, seq: int) -> str: ...
    def decode(self, principal: AuthenticatedPrincipal, session_id: SessionId, token: str) -> int: ...
    def encode_task(self, task: ParentTaskBinding, position: tuple[int, int, int, int]) -> str: ...
    def decode_task(self, task: ParentTaskBinding, token: str) -> tuple[int, int, int, int]: ...


@dataclass(frozen=True, slots=True)
class ObservationRefs:
    """Latest references in the requested prefix or cursor window."""

    turns: tuple[TurnChange, ...]
    inputs: tuple[InputChange, ...]
    goal: GoalChange | None
    plan_selection: PlanModeSelection | None
    sandbox_mode: SandboxSelection | None


SelectObservation = Callable[[ProjectionLog | CommitWindow], ObservationRefs]
SelectTurns = Callable[[ProjectionLog], tuple[TurnChange, ...]]


class SessionObservationPort(Protocol):
    def idle(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> IdleSessionFact | None: ...
    def read(self, principal: AuthenticatedPrincipal, session_id: SessionId, after: int | None,
             select: SelectObservation) -> SessionObservationRead: ...
    def history(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                select: SelectTurns) -> tuple[TurnObservationFact, ...]: ...
    def subscribe(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                  hint: Callable[[], None]) -> AbstractContextManager[None]: ...


class SessionObservation:
    def __init__(self, storage: SessionObservationPort, *, cursors: ObservationCursors,
                 project: Callable[[TurnObservationFact], ObservedTurn], select: SelectObservation,
                 history: SelectTurns):
        self._history = history
        self._select = select
        self._storage = storage
        self._project = project
        self._cursors = cursors

    def subscribe(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                  hint: Callable[[], None]) -> AbstractContextManager[None]:
        return self._storage.subscribe(principal, session_id, hint)

    async def wait(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SessionIdle:
        loop = asyncio.get_running_loop()
        changed = asyncio.Event()
        with self.subscribe(principal, session_id, lambda: loop.call_soon_threadsafe(changed.set)):
            while True:
                changed.clear()
                idle = await asyncio.to_thread(self._storage.idle, principal, session_id)
                if idle is not None:
                    turn = await asyncio.to_thread(self._project, idle.tail) if idle.tail else None
                    reply = turn.active_reply if turn else None
                    return SessionIdle(session_id=session_id, sequence=idle.sequence,
                                       turn_id=turn.turn_id if turn else None,
                                       disposition=turn.disposition if turn else None, answer=reply.text if reply else "")
                # Another Web worker can commit to the shared journal without a local hint.
                try:
                    await asyncio.wait_for(changed.wait(), timeout=3)
                except TimeoutError:
                    continue

    def history(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> tuple[ObservedTurn, ...]:
        return tuple(self._project(fact) for fact in self._storage.history(principal, session_id, self._history))

    def frame(self, principal: AuthenticatedPrincipal, session_id: SessionId,
              cursor: str | None) -> ObservationSnapshot | ObservationChanges | None:
        after = self._cursors.decode(principal, session_id, cursor) if cursor is not None else None
        view = self._storage.read(principal, session_id, after, self._select)
        if after is not None and view.through == after and not view.reset:
            return None
        current = self._cursors.encode(principal, session_id, view.through)
        turns = tuple(self._project(fact) for fact in view.turns)
        if after is None or view.reset:
            return ObservationSnapshot(session_id=session_id, as_of_seq=view.through, cursor=current,
                turns=turns, inputs=view.inputs, goal=view.goal or SessionGoalView(goal=None), reset=view.reset,
                plan_selection=view.plan_selection, sandbox_mode=view.sandbox_mode)
        return ObservationChanges(session_id=session_id, after_seq=after, through_seq=view.through, cursor=current,
            items=tuple(ObservedCommit.project(commit) for commit in view.commits),
            turns=turns, inputs=view.inputs, goal=view.goal if view.goal_changed else None,
            plan_selection=view.plan_selection, plan_selection_changed=view.plan_selection_changed,
            sandbox_mode=view.sandbox_mode)
