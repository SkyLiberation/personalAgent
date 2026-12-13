"""Per-attempt policies. Permissions, retries and the audit envelope stay with the gateway."""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from time import perf_counter
from typing import Any

from personal_agent.capabilities.events import CapabilityEvents, ToolExecution
from personal_agent.kernel.contracts.tool import ToolArtifact, ToolCallerTimeout, ToolDefinition, ToolErrorKind
from personal_agent.kernel.contracts.tool_runtime import ToolAuditSink, ToolGatewayContext
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.rate_limit import InMemoryRateLimiter
from personal_agent.kernel.subscriptions import serial, waterfall
from personal_agent.tools.base import tool_failure

from .tool_attempt import ToolAttempt

logger = logging.getLogger(__name__)


def _report_late_failure(future: Future) -> None:
    if not future.cancelled() and (error := future.exception()) is not None:
        logger.error("late tool attempt failed to settle (%s)", type(error).__name__)


@dataclass(frozen=True, slots=True)
class Dispatch:
    output: ToolArtifact
    timed_out: bool = False
    rate_limited: bool = False
    caller_timeout: ToolCallerTimeout | None = None
    policy_error: str | None = None


@dataclass(frozen=True, slots=True)
class Attempt:
    definition: ToolDefinition
    context: ToolGatewayContext
    completed: int
    previous_timeout: bool

    @property
    def operation(self) -> ToolExecution:
        return ToolExecution(self.context.execution_scope, self.context.tool_call_id, self.definition.name)


@dataclass(frozen=True, slots=True)
class AttemptInfo:
    operation: ToolExecution
    number: int


@dataclass(frozen=True, slots=True)
class ToolPolicies:
    """Trusted, static contributions. Runtime observers have no access to these continuations."""
    guards: tuple[Callable[[AttemptInfo], str | None], ...] = ()
    wrappers: tuple[Callable[[AttemptInfo, Callable[[], None]], None], ...] = ()
    checks: tuple[Callable[[ToolExecution, ToolArtifact], str | None], ...] = ()


def validate_result(definition: ToolDefinition, output: ToolArtifact) -> str | None:
    if output.ok or (definition.result_contract.renders_failure_data and output.data is not None):
        try:
            definition.result_contract.validate(output.data)
        except Exception:
            return f"工具 {definition.name} 的返回结果不符合声明的契约。"
    return None


class ToolPipeline:
    def __init__(self, prompts: PromptCatalog, events: CapabilityEvents, policies: ToolPolicies) -> None:
        self._prompts = prompts
        self._events = events
        self._guards = (self._expired, self._rate_limit)
        self._policies = policies
        self._wrappers = (*policies.wrappers, self._observe_attempt)
        self._rate_limiter = InMemoryRateLimiter()
        self._executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="tool-gateway")
        self._entry_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tool-audit-entry")

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)
        self._entry_writer.shutdown(wait=False)

    @staticmethod
    def with_deadline(definition: ToolDefinition, context: ToolGatewayContext, started: float) -> ToolGatewayContext:
        timeout = definition.governance.timeout_seconds
        if timeout is not None:
            deadline = started + timeout
            if context.deadline is not None:
                deadline = min(deadline, context.deadline)
            context = replace(context, deadline=deadline)
        return context

    def _expired(self, event: Attempt) -> Dispatch | None:
        deadline = event.context.deadline
        if deadline is not None and deadline <= perf_counter():
            return self._timeout(event.definition, event.completed,
                                 ToolCallerTimeout(attempt_id=None, stopped_at=datetime.now(UTC)))
        return None

    def _rate_limit(self, event: Attempt) -> Dispatch | None:
        definition, context = event.definition, event.context
        limit = definition.governance.rate_limit_per_minute
        if limit is None or limit <= 0:
            return None
        subject = context.execution_scope.principal.principal_id
        key = f"{definition.binding.operation_id}:{subject}"
        if self._rate_limiter.allow(key, limit=limit):
            return None
        output = tool_failure(self._prompts.render("tool_gateway.rate_limited", tool_name=definition.name),
                              error_kind="transient")
        return Dispatch(output, timed_out=event.previous_timeout, rate_limited=True)

    def _observe_attempt(self, info: AttemptInfo, proceed: Callable[[], None]) -> None:
        self._events.executing(info.operation, info.number)
        proceed()

    def execute(self, event: Attempt, arguments: Any, audit: ToolAuditSink | None, audit_id: int | None) -> Dispatch:
        denied = serial(self._guards, event)
        if denied is not None:
            return denied
        info = AttemptInfo(event.operation, event.completed + 1)
        result: Dispatch | None = None
        entered = False

        def run() -> None:
            nonlocal result, entered
            entered = True
            result = self._run(event, arguments, audit, audit_id)

        try:
            reason = serial(self._policies.guards, info)
            if reason is not None:
                return Dispatch(tool_failure(reason, error_kind="not_executed"), timed_out=event.previous_timeout)
            waterfall(self._wrappers, info, run)
        except Exception:
            if entered and result is None:
                raise  # A storage/dispatch failure cannot be downgraded to a refusal.
            logger.exception("工具执行策略失败")
            if result is not None:
                result = replace(result, policy_error="工具执行后的策略处理失败。")
        if result is None:
            if entered:
                raise RuntimeError("工具包装器吞掉了派发异常")
            return Dispatch(tool_failure("执行策略未委托工具。", error_kind="not_executed"),
                            timed_out=event.previous_timeout)
        if event.previous_timeout and not result.timed_out:
            return replace(result, timed_out=True)
        return result

    def check(self, operation: ToolExecution, definition: ToolDefinition, dispatch: Dispatch) -> str | None:
        self._events.checking(operation)
        output = dispatch.output
        error = validate_result(definition, output)
        if error is not None or not output.ok:
            return error
        if dispatch.policy_error is not None:
            return dispatch.policy_error
        for check in self._policies.checks:
            try:
                failure = check(operation, output.model_copy(deep=True))
            except Exception:
                logger.exception("工具结果策略失败")
                return "工具结果策略校验失败。"
            if failure is not None:
                return failure if isinstance(failure, str) and failure else "工具结果策略拒绝。"
        return None

    def _run(self, event: Attempt, arguments: Any, audit: ToolAuditSink | None, audit_id: int | None) -> Dispatch:
        definition, context, attempts = event.definition, event.context, event.completed
        attempt = ToolAttempt(audit, audit_id, self._entry_writer)
        if context.deadline is None:
            output = attempt.run(definition, arguments, context)
        else:
            try:
                future = self._executor.submit(attempt.run, definition, arguments, context)
            except RuntimeError:
                return Dispatch(tool_failure("工具派发已关闭。", error_kind="not_executed"))
            if not attempt.completed_by(future, context.deadline):
                timeout = attempt.stop_waiting()
                if not future.cancel():
                    future.add_done_callback(_report_late_failure)
                return self._timeout(definition, attempts + int(timeout.attempt_id is not None), timeout)
            if future.cancelled():
                return Dispatch(tool_failure("工具派发已取消。", error_kind="not_executed"))
            output = future.result()
        if output is None:
            return self._timeout(definition, attempts, attempt.stop_waiting())
        return Dispatch(output, timed_out=attempt.provider_timed_out)

    def _timeout(
        self, definition: ToolDefinition, attempts: int, timeout: ToolCallerTimeout,
    ) -> Dispatch:
        in_progress = timeout.attempt_id is not None
        kind: ToolErrorKind = "transient"
        if attempts == 0:
            kind = "not_executed"
        elif in_progress and definition.governance.business_effect != "read":
            kind = "unknown"
        output = tool_failure(
            self._prompts.render(
                "tool_gateway.timed_out", tool_name=definition.name,
                seconds=definition.governance.timeout_seconds,
            ),
            error_kind=kind,
        )
        if in_progress:
            output = output.model_copy(update={"dispatch_settled": False})
        return Dispatch(output, timed_out=True, caller_timeout=timeout)
