"""Measure the selected executor on its own thread, including a late exit."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from threading import Event, Lock
from time import perf_counter
from typing import Any
from uuid import uuid4

from personal_agent.kernel.contracts.tool import (
    ToolArtifact,
    ToolCallerTimeout,
    ToolDefinition,
    ToolError,
    ToolErrorKind,
    ToolExecutionAttempt,
)
from personal_agent.kernel.contracts.tool_runtime import (
    ToolAuditSink,
    ToolGatewayContext,
)
from personal_agent.tools.base import tool_failure


def _classify_exception(exc: Exception) -> ToolErrorKind:
    if isinstance(exc, ToolError):
        return exc.kind
    if isinstance(exc, (ValueError, TypeError, KeyError)):
        return "invalid_param"
    if isinstance(exc, PermissionError):
        return "permission"
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return "transient"
    return "unrecoverable"


class ToolAttempt:
    def __init__(self, sink: ToolAuditSink | None, audit_id: int | None, entry_writer: ThreadPoolExecutor,
                 current: Callable[[ToolDefinition], bool] | None) -> None:
        self._current = current
        self._sink = sink
        self._audit_id = audit_id
        self._entry_writer = entry_writer
        self._entry_commit: Future[None] | None = None
        self._lock = Lock()
        self._binding_finished = Event()
        self._finished_at: float | None = None
        self._expired = False
        self.attempt_id: str | None = None
        self.provider_timed_out = False

    def stop_waiting(self) -> ToolCallerTimeout:
        with self._lock:
            self._expired = True
            return ToolCallerTimeout(attempt_id=self.attempt_id, stopped_at=datetime.now(UTC))

    def completed_by(self, future: Future, deadline: float) -> bool:
        # Cancellation and pre-entry errors also wake the waiter. A binding
        # that returned on time can finish mandatory audit I/O after the deadline.
        future.add_done_callback(lambda _: self._binding_finished.set())
        self._binding_finished.wait(max(0.0, deadline - perf_counter()))
        if self._finished_at is None:
            return future.done()
        return self._finished_at <= deadline

    def _wait_for_entry_commit(self) -> None:
        if self._entry_commit is not None:
            self._entry_commit.result()

    def run(self, definition: ToolDefinition, arguments: Any, context: ToolGatewayContext) -> ToolArtifact | None:
        if self._current is not None and not self._current(definition):
            return tool_failure("工具已撤销或绑定已变更。", error_kind="not_executed")
        with self._lock:
            if self._expired or (context.deadline is not None and perf_counter() >= context.deadline):
                return None
            attempt_id = uuid4().hex
            context = replace(context, attempt_id=attempt_id)
            attempt = ToolExecutionAttempt(attempt_id=attempt_id, entered_at=datetime.now(UTC))
            if self._sink is not None and self._audit_id is not None:
                # Let the binding enter while its observation is persisted. Both
                # the worker exit and a caller timeout join this same write.
                self._entry_commit = self._entry_writer.submit(self._sink.enter_attempt, self._audit_id, attempt)
            self.attempt_id = attempt_id
        # Only the executable binding contributes to execution time. Admission,
        # audit persistence, queueing and backoff belong to logical call latency.
        started = perf_counter()
        try:
            result = definition.execute(arguments, context)
        except Exception as exc:
            self._finished_at = perf_counter()
            exited_at = datetime.now(UTC)
            self.provider_timed_out = isinstance(exc, TimeoutError)
            result = tool_failure(str(exc)[:500], error_kind=_classify_exception(exc))
        else:
            self._finished_at = perf_counter()
            exited_at = datetime.now(UTC)
        self._binding_finished.set()
        if self._sink is not None and self._audit_id is not None:
            self._wait_for_entry_commit()
            self._sink.exit_attempt(self._audit_id, attempt.model_copy(update={
                "exited_at": exited_at, "duration_ms": (self._finished_at - started) * 1000,
                "outcome": "succeeded" if result.ok else "failed", "error_kind": result.error_kind,
            }))
        return result
