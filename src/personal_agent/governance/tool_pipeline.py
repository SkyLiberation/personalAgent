"""Per-attempt policies. Permissions, retries and the audit envelope stay with the gateway."""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from time import perf_counter
from typing import Any

from personal_agent.capabilities.events import CapabilityEvents, ToolExecution
from personal_agent.capabilities.tool_hooks import (
    ToolCompletion,
    ToolInvocation,
    ToolStages,
)
from personal_agent.governance.tool_policies import ToolLimits
from personal_agent.kernel.contracts.tool import (
    ToolArtifact,
    ToolCallerTimeout,
    ToolDefinition,
    ToolErrorKind,
)
from personal_agent.kernel.contracts.tool_runtime import (
    ToolAuditSink,
    ToolGatewayContext,
)
from personal_agent.kernel.subscriptions import serial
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


def validate_result(definition: ToolDefinition, output: ToolArtifact) -> str | None:
    if output.ok or (definition.result_contract.renders_failure_data and output.data is not None):
        try:
            definition.result_contract.validate(output.data)
        except Exception:
            return f"工具 {definition.name} 的返回结果不符合声明的契约。"
    return None


class ToolPipeline:
    def __init__(self, events: CapabilityEvents, stages: ToolStages,
                 limits: ToolLimits, current: Callable[[ToolDefinition], bool] | None) -> None:
        self._current = current
        self._events = events
        self._guards = (self._expired, self._rate_limit)
        self._stages = stages
        self._timeout_for = limits.timeout
        self._allow = limits.rate() if limits.rate else None
        self._executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="tool-gateway")
        self._entry_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tool-audit-entry")

    def close(self) -> None:
        # A caller timeout can precede physical completion and the final audit write.
        self._executor.shutdown(wait=True, cancel_futures=True)
        self._entry_writer.shutdown(wait=True)

    def with_deadline(self, definition: ToolDefinition, context: ToolGatewayContext, started: float) -> ToolGatewayContext:
        timeout = self._timeout_for(definition.governance) if self._timeout_for else None
        if timeout is not None:
            if not math.isfinite(timeout) or timeout <= 0:
                raise ValueError("无效的工具超时时间")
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
        try:
            if self._allow is None or self._allow(definition, context):
                return None
        except Exception:
            logger.exception("工具限流策略失败")
            return Dispatch(tool_failure("工具限流策略失败。", error_kind="not_executed"),
                            timed_out=event.previous_timeout)
        output = tool_failure('Tool {tool_name} reached its rate limit; try again later.'.format(tool_name=definition.name),
                              error_kind="transient")
        return Dispatch(output, timed_out=event.previous_timeout, rate_limited=True)

    def execute(self, event: Attempt, arguments: Any, audit: ToolAuditSink | None, audit_id: int | None,
                raw: dict[str, Any]) -> Dispatch:
        denied = serial(self._guards, event)
        if denied is not None:
            return denied

        def run() -> Dispatch:
            self._events.executing(event.operation, event.completed + 1)
            return self._run(event, arguments, audit, audit_id)

        result = self._stages.invoke(
            lambda: ToolInvocation(event.operation, "gateway", json.dumps(raw, ensure_ascii=False),
                                   event.definition.binding, event.completed + 1),
            run,
            lambda reason: Dispatch(tool_failure(reason, error_kind="not_executed")),
            lambda call, item: ToolCompletion(call, "succeeded" if item.output.ok else item.output.error_kind or "failed",
                                              item.output.model_dump_json()),
            lambda item: replace(item, policy_error="工具执行后的策略处理失败。"),
        )
        return replace(result, timed_out=True) if event.previous_timeout and not result.timed_out else result

    def check(self, operation: ToolExecution, definition: ToolDefinition, dispatch: Dispatch) -> str | None:
        self._events.checking(operation)
        output = dispatch.output
        error = validate_result(definition, output)
        if error is not None or not output.ok:
            return error
        if dispatch.policy_error is not None:
            return dispatch.policy_error
        for check in self._stages.checks:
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
        attempt = ToolAttempt(audit, audit_id, self._entry_writer, self._current)
        # A caller deadline also guards queue entry. It must not move an inline
        # operation off the thread holding the session writer's reentrant lock.
        if context.deadline is None or definition.governance.timeout_seconds is None:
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
            'Tool {tool_name} timed out (>{seconds}s).'.format(tool_name=definition.name,
                seconds=definition.governance.timeout_seconds,
            ),
            error_kind=kind,
        )
        if in_progress:
            output = output.model_copy(update={"dispatch_settled": False})
        return Dispatch(output, timed_out=True, caller_timeout=timeout)
