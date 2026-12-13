"""Run adjacent parallel-safe calls in bounded groups and settle each completed call."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime

from personal_agent.kernel.prompt_registry import PromptCatalog

from .models import (
    ActionObservation,
    DecisionFeedback,
    ToolCallInterval,
    ToolCallProposal,
)


@dataclass(frozen=True, slots=True)
class ActionResult:
    action_id: str
    interaction_input: ActionObservation | DecisionFeedback
    interval: ToolCallInterval | None = None

    @classmethod
    def rejection(cls, feedback: DecisionFeedback, started_at: datetime,
                  pending: ToolCallInterval | None = None) -> "ActionResult":
        settled_at = datetime.now(UTC)
        interval = (pending.settle(settled_at) if pending is not None
                    else ToolCallInterval(call_id=feedback.action_id, started_at=started_at, settled_at=settled_at))
        return cls(feedback.action_id, feedback.before_dispatch(), interval)


def dispatch_action_batches(
    actions: list[ToolCallProposal], *, limit: int, prompts: PromptCatalog,
    execute: Callable[[ToolCallProposal], ActionResult],
    accept_group: Callable[[list[ToolCallProposal]], dict[str, ToolCallInterval]],
    settle: Callable[[ToolCallProposal, ActionResult, ToolCallInterval], None],
    reject: Callable[[DecisionFeedback, datetime], None],
) -> None:
    remaining = iter(actions)
    action = next(remaining, None)
    while action is not None:
        group = [action]
        if limit > 1 and action.concurrency == "parallel":
            action = next(remaining, None)
            while action is not None and len(group) < limit and action.concurrency == "parallel":
                group.append(action)
                action = next(remaining, None)
        else:
            action = next(remaining, None)

        intervals = accept_group(group)
        group = [item for item in group if item.action_id in intervals]
        results: list[ActionResult] = []
        if not group:
            continue
        if len(group) == 1:
            item = group[0]
            result = execute(item)
            settle(item, result, intervals[item.action_id])
            results.append(result)
        else:
            with ThreadPoolExecutor(max_workers=len(group)) as pool:
                futures = {pool.submit(execute, item): item for item in group}
                failure: Exception | None = None
                for future in as_completed(futures):
                    item = futures[future]
                    try:
                        result = future.result()
                    except Exception as error:
                        failure = failure or error
                        continue
                    settle(item, result, intervals[item.action_id])
                    results.append(result)
                if failure is not None:
                    raise failure
        if action is not None and any(
            isinstance(result.interaction_input, ActionObservation)
            and result.interaction_input.payload.get("dispatch_settled") is False
            for result in results
        ):
            skip_started = datetime.now(UTC)
            for item in (action, *remaining):
                reject(DecisionFeedback(action_id=item.action_id, reason_code="prior_dispatch_unsettled",
                    message=prompts.get("conversation.dispatch.unsettled").template,
                    immutable_fields=("action_id",)), skip_started)
            break
