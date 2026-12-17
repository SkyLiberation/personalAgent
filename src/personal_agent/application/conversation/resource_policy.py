"""Synchronous resource decisions for a preset. The runtime owns dispatch, receipts and recovery."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, Self, runtime_checkable

from .deferred_results import DeferredBudgetLimits, DeferredReservation, DeferredTurnState, DeferredUsage
from .models import ActionObservation, CommittedUsage, DecisionFeedback, InteractionTrace, ToolCallProposal
from .turn_policy import StopTurn


@dataclass(frozen=True, slots=True)
class ResultAllowance:
    deadline: datetime
    tokens: int | None
    steps: int | None
    tools: int | None


@dataclass(frozen=True, slots=True)
class DispatchDenied:
    message: str
    feedback: tuple[DecisionFeedback, ...]


@runtime_checkable
class ResourcePolicy(Protocol):
    """One implementation per preset, derived per child without mutating its parent."""

    def for_child(self, allowance: DeferredUsage, *, unscoped: bool) -> Self: ...

    def pre_step(self, trace: InteractionTrace, usage: CommittedUsage, *, claiming: bool = False) -> StopTurn | None: ...

    def output_limit(self, trace: InteractionTrace, usage: CommittedUsage) -> int: ...

    def before_send(self, trace: InteractionTrace, usage: CommittedUsage, *, main_step: bool) -> None: ...

    def permits_dispatch(self, trace: InteractionTrace) -> bool: ...

    def before_dispatch(self, trace: InteractionTrace, usage: CommittedUsage, actions: Sequence[ToolCallProposal],
                        reconcile: Callable[[InteractionTrace], InteractionTrace]) -> DispatchDenied | None: ...

    def tools_available(self, trace: InteractionTrace, usage: CommittedUsage) -> bool: ...

    def allocate(self, trace: InteractionTrace, usage: CommittedUsage,
                 actions: Sequence[ToolCallProposal]) -> tuple[list[ToolCallProposal], list[DecisionFeedback]]: ...

    @property
    def parallelism(self) -> int: ...

    def after_tool(self, usage: CommittedUsage, result: ActionObservation | DecisionFeedback) -> CommittedUsage: ...

    def deferred_deadline(self, start: datetime) -> datetime: ...

    def may_resume(self, trace: InteractionTrace) -> bool: ...

    def shared_limits(self, trace: InteractionTrace) -> DeferredBudgetLimits: ...

    def child_allowance(self) -> DeferredUsage: ...

    def admits_reservation(self, usage: CommittedUsage, state: DeferredTurnState, limits: DeferredBudgetLimits,
                           candidate: DeferredReservation) -> bool: ...

    def child_charge(self, reserved: DeferredUsage, actual: DeferredUsage | None) -> DeferredUsage: ...

    def result_allowance(self, origin: InteractionTrace) -> ResultAllowance | None: ...
