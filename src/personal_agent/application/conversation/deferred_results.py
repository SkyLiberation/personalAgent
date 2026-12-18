"""Persisted inbox, waiting and budget facts of an original Conversation turn."""

from datetime import datetime
from typing import TYPE_CHECKING, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from personal_agent.kernel.contracts.background import CompletionNotice, DeferredWorkRef, ParentTaskBinding
from personal_agent.kernel.contracts.scope import TurnId

if TYPE_CHECKING:
    from .models import InteractionTrace


AWAIT_RESULTS = "await_results"
WAITING_TEXT = "已受理，正在等待结果。"
DEFERRED_CLOSED_TEXT = "原任务的后台处理已关闭。"


def parent_task(trace: "InteractionTrace") -> ParentTaskBinding:
    return ParentTaskBinding(principal=trace.principal, session_id=trace.session_id, turn_id=trace.turn_id)


def result_owner(trace: "InteractionTrace") -> ParentTaskBinding:
    return trace.job_result.origin if trace.job_result is not None else parent_task(trace)


def can_finish_with_jobs(trace: "InteractionTrace") -> bool:
    return trace.source_platform == "web" and trace.goal_round is None and not trace.session_id.startswith("child_")


class _DeferredRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DeferredWait(_DeferredRecord):
    refs: tuple[DeferredWorkRef, ...] = Field(min_length=1)
    progress: str | None = None
    deadline: AwareDatetime | None = None


class DeferredUsage(_DeferredRecord):
    tokens: int = Field(default=0, ge=0)
    steps: int = Field(default=0, ge=0)


class DeferredBudgetLimits(_DeferredRecord):
    max_total_tokens: int | None = Field(ge=0)
    max_steps: int | None = Field(ge=1)
    max_activations: int = Field(ge=0)
    max_total_activations: int | None = Field(ge=0)
    max_jobs: int = Field(ge=0)
    deadline_at: AwareDatetime
    max_tool_calls: int | None = Field(default=None, ge=0)
    job_result_delivery: Literal["wakeup", "quiet"] = "quiet"

    @property
    def metered(self) -> bool:
        return self.max_total_tokens is not None or self.max_steps is not None


class DeferredReservation(_DeferredRecord):
    parent: ParentTaskBinding
    work: DeferredWorkRef
    child_ref: str | None = Field(default=None, min_length=1)
    output_paths: tuple[str, ...] = ()
    actual: DeferredUsage | None = None

    @model_validator(mode="after")
    def validate_assignment(self) -> Self:
        if (self.work.kind == "activation") != (self.child_ref is not None):
            raise ValueError("子激活必须绑定子会话，后台作业不得绑定子会话")
        if self.output_paths and self.child_ref is None:
            raise ValueError("指定产物路径必须绑定写入者")
        if len(set(self.output_paths)) != len(self.output_paths) or any(not path for path in self.output_paths):
            raise ValueError("指定产物路径不得为空或重复")
        return self


class DeferredDelivery(_DeferredRecord):
    notice: CompletionNotice
    consumer_turn_id: TurnId | None = None
    via_tool: bool = False
    step_no: int | None = Field(default=None, ge=1)
    late: bool = False


class JobResultSource(_DeferredRecord):
    origin: ParentTaskBinding
    delivery_ids: tuple[str, ...] = Field(min_length=1)
    works: tuple[DeferredWorkRef, ...] = Field(min_length=1)
    remaining_tokens: int | None = Field(gt=0)
    remaining_steps: int | None = Field(gt=0)
    remaining_tool_calls: int | None = Field(default=None, ge=0)


class DeferredWaiting(_DeferredRecord):
    parent: ParentTaskBinding
    wait: DeferredWait
    wake_requested: bool = False


class DeferredTurnState(_DeferredRecord):
    limits: DeferredBudgetLimits | None = None
    reservations: tuple[DeferredReservation, ...] = ()
    deliveries: tuple[DeferredDelivery, ...] = ()
    waiting: DeferredWaiting | None = None
    closed_parents: tuple[ParentTaskBinding, ...] = ()
    continuation_parent: ParentTaskBinding | None = None

    def close(self, parent: ParentTaskBinding) -> Self:
        if parent in self.closed_parents:
            return self
        waiting = self.waiting
        return self.model_copy(update={
            "closed_parents": (*self.closed_parents, parent),
            "waiting": None if waiting is not None and waiting.parent == parent else waiting,
            "continuation_parent": None if self.continuation_parent == parent else self.continuation_parent,
        })

    def known_work(self, parent: ParentTaskBinding) -> set[DeferredWorkRef]:
        return ({item.work for item in self.reservations if item.parent == parent}
                | {item.notice.work for item in self.deliveries if item.notice.parent == parent})

    def pending(self, parent: ParentTaskBinding | None = None, *,
                consumer: TurnId | None = None) -> tuple[CompletionNotice, ...]:
        return tuple(item.notice for item in self.deliveries if item.step_no is None and not item.late
                     and item.consumer_turn_id == consumer
                     and item.notice.parent not in self.closed_parents
                     and (parent is None or parent == item.notice.parent))

    def unfinished(self, parent: ParentTaskBinding | None = None) -> tuple[DeferredWorkRef, ...]:
        delivered = {(item.notice.parent, item.notice.work) for item in self.deliveries}
        return tuple(item.work for item in self.reservations
                     if item.parent not in self.closed_parents
                     and (parent is None or item.parent == parent)
                     and (item.parent, item.work) not in delivered)

    def awaiting_child_delivery(self) -> bool:
        """Closing a parent stops new work; already admitted children still have to settle."""
        delivered = {item.notice.work for item in self.deliveries}
        return any(item.work.kind == "activation" and item.work not in delivered for item in self.reservations)

    def writer_for(self, output_path: str) -> str | None:
        return next((item.child_ref for item in self.reservations if output_path in item.output_paths), None)

    def active_writer_for(self, output_path: str, *, turn_finished: bool) -> str | None:
        return next((item.child_ref for item in self.reservations if output_path in item.output_paths
                     and (not turn_finished or item.actual is None)), None)

    def ready_parents(self, now: datetime) -> tuple[ParentTaskBinding, ...]:
        waiting = self.waiting
        if waiting is not None:
            wait = waiting.wait
            if (waiting.wake_requested or (wait.deadline is not None and wait.deadline <= now)
                    or any(item.work in wait.refs for item in self.pending(waiting.parent))):
                return (waiting.parent,)
            return ()
        # A claimed result keeps driving this turn after a crash between completed steps.
        parents = (item.notice.parent for item in self.deliveries
                   if not item.late and item.notice.parent not in self.closed_parents)
        if self.continuation_parent is None:
            return tuple(dict.fromkeys(parents))
        return tuple(dict.fromkeys((self.continuation_parent, *parents)))
