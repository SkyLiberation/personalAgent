"""Recover identities and activation timelines from the authorized parent session."""

from datetime import UTC, datetime
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, TypeAdapter

from personal_agent.kernel.contracts.background import (
    CompletionStatus,
    ParentTaskBinding,
)
from personal_agent.kernel.contracts.scope import SessionId, TurnId
from personal_agent.plugins.core.session_data.commits import Change
from personal_agent.plugins.core.session_data.records import PluginRecord
from personal_agent.plugins.session.session_projection.cache import StateSchema
from personal_agent.plugins.session.session_projection.registry import (
    ProjectionRegistry,
)
from personal_agent.plugins.session.session_projection.state import ProjectionDefinition

from .contracts import ChildActivation, PendingChildDelivery


class Identity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    child_ref: SessionId
    creator_turn: TurnId
    profile: str
    provider: str


class Reserved(PluginRecord):
    kind: ClassVar[str] = "plugin:subagent/reserved"
    identity: Identity
    activation_id: str
    parent_turn: TurnId
    at: datetime

    @classmethod
    def of(cls, request: ChildActivation) -> "Reserved":
        child = request.session
        identity = Identity(
            child_ref=child.child_ref,
            creator_turn=child.creator.turn_id,
            profile=child.profile,
            provider=child.provider,
        )
        return cls(
            identity=identity, activation_id=request.id, parent_turn=request.parent.turn_id, at=datetime.now(UTC)
        )


class Reported(PluginRecord):
    kind: ClassVar[str] = "plugin:subagent/reported"
    activation_id: str
    status: CompletionStatus
    at: datetime

    @classmethod
    def of(cls, delivery: PendingChildDelivery) -> "Reported":
        return cls(activation_id=delivery.activation.id, status=delivery.result.status, at=datetime.now(UTC))


class Activity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    child_ref: SessionId
    parent_turn: TurnId
    reserved_at: datetime
    report: Reported | None = None


Catalog = dict[SessionId, Identity]
Timeline = dict[str, Activity]


def catalog(state: Catalog, change: Change) -> Catalog:
    if isinstance(change, Reserved):
        child = change.identity
        if state.setdefault(child.child_ref, child) != child:
            raise ValueError("同一子会话存在冲突身份")
    return state


def timeline(state: Timeline, change: Change) -> Timeline:
    if isinstance(change, Reserved):
        state[change.activation_id] = Activity(
            child_ref=change.identity.child_ref, parent_turn=change.parent_turn, reserved_at=change.at
        )
    elif isinstance(change, Reported):
        activity = state[change.activation_id]
        state[change.activation_id] = activity.model_copy(update={"report": change})
    return state


CATALOG = ProjectionDefinition("subagent.catalog", dict, catalog, StateSchema(1, TypeAdapter(Catalog)))
TIMELINE = ProjectionDefinition("subagent.timeline", dict, timeline, StateSchema(1, TypeAdapter(Timeline)))


class MemberHistory:
    def __init__(self, registry: ProjectionRegistry) -> None:
        self._registry = registry
        self._catalog = registry.handle(CATALOG)
        self._timeline = registry.handle(TIMELINE)

    def read(self, parent: ParentTaskBinding) -> tuple[Catalog, Timeline]:
        with self._registry.reader(parent.principal, parent.session_id, self._catalog, self._timeline) as refresh:
            snapshot = refresh()
            return self._catalog.state_of(snapshot), self._timeline.state_of(snapshot)
