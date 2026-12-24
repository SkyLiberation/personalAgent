"""Identity and immutable delivery contract for deferred Conversation work."""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .derivation import canonical_digest
from .resource import ResourceRef
from .scope import AuthenticatedPrincipal, SessionId, TurnId


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ParentTaskBinding(_Record):
    principal: AuthenticatedPrincipal
    session_id: SessionId
    turn_id: TurnId


@dataclass(frozen=True, slots=True)
class LocalMember:
    root: ParentTaskBinding
    session_id: SessionId

    @property
    def is_lead(self) -> bool:
        return self.session_id == self.root.session_id


class DeferredWorkRef(_Record):
    kind: Literal["activation", "job"]
    id: str = Field(min_length=1)


class DeferredOutput(_Record):
    slot: str = Field(pattern=r"^[0-9a-f]{64}$")
    ref: ResourceRef


CompletionStatus = Literal["succeeded", "failed", "timed_out", "cancelled", "unknown", "blocked"]


class CompletionNotice(_Record):
    work: DeferredWorkRef
    parent: ParentTaskBinding
    version: int = Field(default=1, ge=1)
    status: CompletionStatus
    summary: str = Field(default="", max_length=24_000)
    resource_refs: tuple[ResourceRef, ...] = ()
    outputs: tuple[DeferredOutput, ...] = ()
    source_order: int = Field(default=0, ge=0)
    suppress_wakeup: bool = False
    holds_capacity: bool = False

    @property
    def resources(self) -> tuple[ResourceRef, ...]:
        return (*self.resource_refs, *(item.ref for item in self.outputs))

    @property
    def delivery_id(self) -> str:
        return canonical_digest({"work": self.work, "parent": self.parent, "version": self.version})
