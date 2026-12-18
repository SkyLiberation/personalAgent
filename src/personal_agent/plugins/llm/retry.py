"""llm-retry plugin. Decide whether and when to repeat a failed model request."""

from datetime import timedelta

from personal_agent.capabilities.contracts.model_failure import (
    ModelRequestError,
    ModelRetryPlan,
    ModelRetryStop,
    RequestErrorHandler,
)


def retry_handler() -> RequestErrorHandler:
    return RequestErrorHandler(_retry)


def _retry(event: ModelRequestError) -> ModelRetryPlan | ModelRetryStop | None:
    policy, failure = event.policy, event.failure
    if failure.reason not in policy.retryable:
        return None
    if event.consumed >= event.limit:
        return "retry_budget_exhausted"
    if event.pending is not None:
        return event.pending
    delay = failure.retry_after_seconds
    if delay is None:
        delay = min(policy.maximum_seconds, policy.initial_seconds * 2 ** min(event.consumed, 4))
    if delay > policy.maximum_seconds:
        return "retry_delay_exceeds_policy"
    return ModelRetryPlan(failure=failure, retry_at=failure.observed_at + timedelta(seconds=delay))
