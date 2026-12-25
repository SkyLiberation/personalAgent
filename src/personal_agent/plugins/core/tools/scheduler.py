"""Run adjacent parallel-safe calls in bounded groups and settle each completed call."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import UTC, datetime

from personal_agent.application.conversation.models import (
    ActionObservation,
    DecisionFeedback,
    FinalMessage,
    ToolCallInterval,
    ToolCallProposal,
)

from .control_tools import ControlToolCall

DISPATCH_UNSETTLED_TEXT = (
    'A tool from the preceding group is still running. The remaining calls in this step were '
    'stopped. Use the receipts already returned to decide how to continue.'
)


@dataclass(frozen=True, slots=True)
class ActionResult:
    action_id: str
    interaction_input: ActionObservation | DecisionFeedback | ControlToolCall | FinalMessage
    interval: ToolCallInterval | None = None

    @classmethod
    def rejection(cls, feedback: DecisionFeedback, started_at: datetime,
                  pending: ToolCallInterval | None = None) -> "ActionResult":
        settled_at = datetime.now(UTC)
        interval = (pending.settle(settled_at) if pending is not None
                    else ToolCallInterval(call_id=feedback.action_id, started_at=started_at, settled_at=settled_at))
        return cls(feedback.action_id, feedback.before_dispatch(), interval)


def dispatch_action_batches(
    actions: list[ToolCallProposal], *, limit: int, execute: Callable[[ToolCallProposal], ActionResult],
    accept_group: Callable[[list[ToolCallProposal], tuple[str, ...]], dict[str, ToolCallInterval]],
    settle: Callable[[ToolCallProposal, ActionResult, ToolCallInterval], None],
    reject: Callable[[DecisionFeedback, datetime], None],
) -> None:
    if limit < 1:
        raise ValueError("工具并发上限必须为正数")

    def commit(item: ToolCallProposal, result: ActionResult, interval: ToolCallInterval) -> bool:
        settle(item, result, interval)
        observation = result.interaction_input
        return isinstance(observation, ActionObservation) and observation.payload.get("dispatch_settled") is False

    index = 0
    unsettled = False
    while index < len(actions) and not unsettled:
        first = actions[index]
        if (limit == 1 or first.concurrency != "parallel" or index + 1 == len(actions)
                or actions[index + 1].concurrency != "parallel"):
            index += 1
            accepted = accept_group([first], ())
            if first.action_id in accepted:
                unsettled = commit(first, execute(first), accepted[first.action_id])
            continue

        end = index + 1
        while end < len(actions) and actions[end].concurrency == "parallel":
            end += 1
        running: dict[Future[ActionResult], tuple[ToolCallProposal, ToolCallInterval]] = {}
        failure: BaseException | None = None
        with ThreadPoolExecutor(max_workers=min(limit, end - index)) as pool:
            while running or (index < end and not unsettled and failure is None):
                # Drain completions that arrived while an earlier receipt was being persisted.
                if index < end and not unsettled and failure is None and not any(f.done() for f in running):
                    group = actions[index:min(end, index + limit - len(running))]
                    index += len(group)
                    try:
                        active = tuple(item.action_id for item, _ in running.values())
                        accepted = accept_group(group, active)
                        for item in group:
                            if item.action_id in accepted:
                                running[pool.submit(execute, item)] = (item, accepted[item.action_id])
                    except BaseException as error:
                        failure = error
                if not running:
                    continue
                # An exception stops admission. Every submitted call still gets a settlement attempt.
                done, _ = wait(running, return_when=FIRST_COMPLETED)
                for future in done:
                    item, interval = running.pop(future)
                    try:
                        unsettled |= commit(item, future.result(), interval)
                    except BaseException as error:
                        if failure is None:
                            failure = error
        if failure is not None:
            raise failure

    if unsettled:
        skip_started = datetime.now(UTC)
        for item in actions[index:]:
            reject(DecisionFeedback(action_id=item.action_id, reason_code="prior_dispatch_unsettled",
                message=DISPATCH_UNSETTLED_TEXT,
                immutable_fields=("action_id",)), skip_started)
