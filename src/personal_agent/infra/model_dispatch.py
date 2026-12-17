"""Enforce transport grants, dispatch bounds and durable recovery decisions."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from threading import Event
from typing import Never, TypeVar

from personal_agent.capabilities.contracts.model import (
    ModelInvocationContinuation,
    ModelInvocationUnavailable,
)
from personal_agent.capabilities.contracts.model_failure import (
    TRANSIENT_FAILURES,
    ModelRequestError,
    ModelRetryPending,
    ModelRetryPlan,
    ModelRetryPolicy,
    ModelRetryStop,
    ProviderFailure,
    RequestRecovery,
)
from personal_agent.kernel.logging_utils import log_event

_Result = TypeVar("_Result")

_LOGGER = logging.getLogger(__name__)


class ModelDispatchRequired(Exception):
    """The recorded originals ended before the request could be decoded."""


def replay_terminal_provider_failure(invocation: ModelInvocationContinuation) -> None:
    latest = next((attempt for attempt in reversed(invocation.attempts) if attempt.dispatched), None)
    failure = latest.failure if latest is not None else None
    if failure is not None and failure.reason not in TRANSIENT_FAILURES:
        raise ModelInvocationUnavailable(invocation.operation, failure)


class ModelDispatch:
    """One budget across protocol repairs, earlier requests of this Step, and restarts."""

    def __init__(
        self, invocation: ModelInvocationContinuation, *, policy: ModelRetryPolicy, retry_limit: int,
        timeout_seconds: float, max_repairs: int, provider: str, recovery: RequestRecovery,
    ) -> None:
        self._invocation = invocation
        self._policy = policy
        self._provider = provider
        self._recovery = recovery
        previous = (*invocation.previous_step_attempts, *invocation.attempts)
        dispatched = tuple(attempt for attempt in previous if attempt.dispatched)
        first_route = next((attempt.route for attempt in previous if attempt.route is not None), None)
        self._limit = min(retry_limit, first_route.transport_retry_limit) if first_route else retry_limit
        self._consumed = sum(attempt.transport_retry for attempt in dispatched)
        previous_deadline = next((attempt.retry_deadline_at for attempt in previous
                                  if attempt.retry_deadline_at is not None), None)
        call_deadline = previous_deadline or datetime.now(UTC) + timedelta(
            seconds=timeout_seconds * (self._limit + max_repairs + 1) + self._policy.maximum_seconds * self._limit,
        )
        self.deadline_at = min(call_deadline, invocation.deadline_at) if invocation.deadline_at else call_deadline
        self.retry_count = 0
        self.retry_errors: list[str] = []

    def _recovered_failure(self, repair: int) -> ModelInvocationUnavailable | None:
        attempt = next((attempt for attempt in reversed(self._invocation.attempts)
                        if attempt.dispatched and attempt.protocol_repair_no == repair), None)
        if attempt is None:
            return None
        if any(record.attempt_id == attempt.attempt_id for record in self._invocation.response_records):
            return None
        failure = attempt.failure
        pending = self._invocation.pending_retry
        if failure is None and pending is not None and pending.failure.attempt_id == attempt.attempt_id:
            failure = pending.failure
        if failure is None:
            fields = {"observed_at": attempt.caller_timed_out_at} if attempt.caller_timed_out_at else {}
            failure = ProviderFailure(attempt_id=attempt.attempt_id,
                                      reason="timeout" if attempt.caller_timed_out else "unknown_result", **fields)
        return ModelInvocationUnavailable(self._invocation.operation, failure)

    def _stop(self, error: ModelInvocationUnavailable, reason: ModelRetryStop) -> Never:
        error.stop_reason = reason
        log_event(_LOGGER, logging.WARNING, "llm.retry.stopped", operation=error.operation,
                  attempt_id=error.attempt_id, reason=error.failure.reason, stop_reason=reason,
                  provider_diagnostics=error.diagnostics.model_dump(exclude_none=True) if error.diagnostics else None)
        raise error

    def _plan(self, error: ModelInvocationUnavailable, pending: ModelRetryPlan | None) -> ModelRetryPlan:
        failure = error.failure
        if failure.attempt_id is None:
            self._stop(error, "terminal_failure")
        decision = self._recovery.decide(ModelRequestError(
            invocation_id=self._invocation.invocation_id, operation=self._invocation.operation,
            provider=self._provider, failure=failure, policy=self._policy, consumed=self._consumed,
            limit=self._limit, deadline_at=self.deadline_at, pending=pending,
        ))
        if not isinstance(decision, ModelRetryPlan):
            self._stop(error, decision)
        if failure.reason not in TRANSIENT_FAILURES:
            self._stop(error, "terminal_failure")
        if decision.failure != failure or (pending is not None and pending != decision):
            raise ValueError("恢复插件改变了失败前驱或已登记的重试计划")
        if self._consumed >= self._limit:
            self._stop(error, "retry_budget_exhausted")
        delay = (decision.retry_at - failure.observed_at).total_seconds()
        if delay > self._policy.maximum_seconds or delay < round(failure.retry_after_seconds or 0, 6):
            self._stop(error, "retry_delay_exceeds_policy")
        if decision.retry_at >= self.deadline_at or datetime.now(UTC) >= self.deadline_at:
            self._stop(error, "deadline_exceeded")
        return decision

    def _await_plan(self, plan: ModelRetryPlan, pending: ModelRetryPlan | None) -> None:
        if pending != plan:
            log_event(_LOGGER, logging.WARNING, "llm.retry.scheduled", operation=self._invocation.operation,
                      attempt_id=plan.failure.attempt_id, reason=plan.failure.reason,
                      retry_at=plan.retry_at.isoformat(), max_retries=self._limit)
        delay = (plan.retry_at - datetime.now(UTC)).total_seconds()
        if self._invocation.durable_retry:
            if pending != plan or delay > 0:
                raise ModelRetryPending(plan)
        elif delay > 0:
            Event().wait(delay)

    def send(
        self, repair: int, *,
        prepare: Callable[[], tuple[int, Callable[[str | None, float], _Result]]],
    ) -> _Result:
        error = self._recovered_failure(repair)
        pending = self._invocation.pending_retry
        while True:
            if error is not None:
                plan = self._plan(error, pending)
                self._await_plan(plan, pending)
            current_limit, dispatch = prepare()
            remaining = (self.deadline_at - datetime.now(UTC)).total_seconds()
            if remaining <= 0:
                self._stop(error or ModelInvocationUnavailable(
                    self._invocation.operation, ProviderFailure(reason="timeout"),
                ), "deadline_exceeded")
            predecessor = error.attempt_id if error is not None else None
            if error is not None and self._consumed >= min(current_limit, self._limit):
                self._stop(error, "retry_budget_exhausted")
            try:
                result = dispatch(predecessor, remaining)
            except ModelInvocationUnavailable as received:
                if received.attempt_id is None or getattr(received, "model_before_send_failed", False):
                    raise
                if error is not None:
                    self._record_retry(error)
                error = received
                pending = None
            else:
                if error is not None:
                    self._record_retry(error)
                return result

    def _record_retry(self, previous_failure: ModelInvocationUnavailable) -> None:
        self._consumed += 1
        self.retry_count += 1
        self.retry_errors.append(str(previous_failure))
