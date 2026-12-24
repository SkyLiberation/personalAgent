from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
)

from personal_agent.application.artifacts.models import ContentDigest
from personal_agent.application.workspace.sandbox import EffectiveSandboxPolicy
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool import ToolBindingIdentity
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin

from ..todo import TodoItemRef

Cancelled = Callable[[str, str], bool]


@dataclass(frozen=True, slots=True)
class Charge:
    seconds: float
    pending: bool = False


@dataclass(frozen=True, slots=True)
class ProcessProgress:
    """Derived from one command, never serialized or used as a second journal."""

    reserved: float
    status: str | None
    elapsed: float | None

    def charge(self) -> Charge:
        pending = self.status in {None, "dispatching", "unknown"}
        return Charge(self.reserved if pending or self.elapsed is None else self.elapsed, pending)


DeferredCharge = Callable[[ContentDigest, float], Charge | None]


class Admission(BaseModel, ABC):
    model_config = ConfigDict(extra="forbid", frozen=True)
    action_id: str = Field(min_length=1)
    origin: ModelToolOrigin
    execution_scope: ExecutionScope
    request_digest: ContentDigest
    binding: ToolBindingIdentity
    todo_item: TodoItemRef | None = None

    @property
    def bound_policy(self) -> EffectiveSandboxPolicy | None:
        return None

    def require_successor(self, current: Admission) -> None:
        """Protect execution facts in addition to the immutable admission fields."""

    @property
    def process(self) -> ProcessProgress | None:
        return None

    @property
    def receipt_unknown(self) -> bool:
        return False

    @property
    def shared_files(self) -> tuple[ResourceRef, ...]:
        """Only explicitly shareable files may cross a local delegation edge."""
        return ()

    @property
    def published(self) -> tuple[ResourceRef, ...] | None:
        return None

    @property
    def resources(self) -> tuple[ResourceRef, ...]:
        return self.published or ()

    def child_resources(self, read_text: Callable[[ResourceRef], str]) -> tuple[ResourceRef, ...]:
        """Only a receipt with a typed publication contract may expose nested resources."""
        return ()

    @property
    @abstractmethod
    def retain_history(self) -> bool: ...

    @property
    def can_read_existing(self) -> bool:
        return False

    def active_process(self, cancelled: Cancelled) -> ProcessProgress | None:
        process = self.process
        if process is None or (process.status is None and cancelled(self.action_id, self.request_digest)):
            return None
        return process

    def charge(self, cancelled: Cancelled, deferred: DeferredCharge | None) -> Charge | None:
        process = self.active_process(cancelled)
        return process.charge() if process else None

    def unsettled(self, cancelled: Cancelled) -> bool:
        return False


class ProcessAdmission(Admission):
    """A process can finish before the receipt is published. Reconcile that gap without redispatch."""

    @property
    @abstractmethod
    def receipt_status(self) -> str | None: ...

    @property
    @abstractmethod
    def process(self) -> ProcessProgress | None: ...

    @property
    def receipt_unknown(self) -> bool:
        return self.receipt_status == "unknown"

    @property
    def can_read_existing(self) -> bool:
        if self.receipt_status is not None and not self.receipt_unknown:
            return True
        process = self.process
        return process is not None and process.status is not None

    def unsettled(self, cancelled: Cancelled) -> bool:
        return self.receipt_status in {None, "unknown"} and self.active_process(cancelled) is not None
