"""One logical submission, scoped stream and physical adapter renewal."""

from __future__ import annotations

from threading import Event, Lock
from typing import Any, Callable

from personal_agent.capabilities.contracts.model import (
    ModelCapacityCheck,
    ModelDelta,
    ModelInfo,
    ModelInvocationContinuation,
    ModelResponseSink,
    ModelSelectionUnavailable,
    StreamConsumer,
    StreamFinish,
    StreamUsage,
    StructuredModelClient,
    StructuredModelRequest,
    StructuredModelResponse,
    StructuredOutputT,
)
from personal_agent.capabilities.contracts.model_failure import ModelRetryPending
from personal_agent.infra.model_providers import ModelTransport
from personal_agent.infra.structured_model import (
    ObservedStructuredModelClient,
    TracePayloadPolicy,
)
from personal_agent.kernel.subscriptions import notify


class _CallDispatch:
    """Reuse the first physical adapter once, then resolve the same Step selection."""

    def __init__(self, first: ModelTransport, next_adapter: Callable[[], ModelTransport]) -> None:
        self._first = first
        self._unused_first: ModelTransport | None = first
        self._next = next_adapter
        self.emit: Callable[[ModelDelta | StreamUsage], None] | None = None

    def _take_adapter(self) -> ModelTransport:
        if self._unused_first is not None:
            adapter, self._unused_first = self._unused_first, None
            return adapter
        return self._next()

    def measure_capacity(self, request: StructuredModelRequest[Any]) -> ModelCapacityCheck | None:
        return self._first.measure_capacity(request)

    def generate(
        self,
        request: StructuredModelRequest[StructuredOutputT],
        *,
        response_sink: ModelResponseSink | None = None,
        continuation: ModelInvocationContinuation | None = None,
        before_send: Callable[[ModelCapacityCheck | None], None] | None = None,
    ) -> StructuredModelResponse[StructuredOutputT]:
        return self._first.generate(request, continuation=continuation, response_sink=response_sink,
                                    before_send=before_send, dispatch_adapter=self._take_adapter, emit=self.emit)


class PreparedCall:
    def __init__(
        self,
        info: ModelInfo,
        first: ModelTransport,
        next_adapter: Callable[[], ModelTransport],
        *,
        trace_payload_policy: TracePayloadPolicy | None,
    ) -> None:
        self._info = info
        self._dispatch = _CallDispatch(first, next_adapter)
        self._trace_payload_policy = trace_payload_policy
        self._lock = Lock()
        self._submitted = False

    @property
    def info(self) -> ModelInfo:
        return self._info

    def measure_capacity(self, request: StructuredModelRequest[Any]) -> ModelCapacityCheck | None:
        return self._dispatch.measure_capacity(request)

    def generate(
        self,
        request: StructuredModelRequest[StructuredOutputT],
        *,
        response_sink: ModelResponseSink | None = None,
        continuation: ModelInvocationContinuation | None = None,
        before_send: Callable[[ModelCapacityCheck | None], None] | None = None,
    ) -> StructuredModelResponse[StructuredOutputT]:
        return self._submit(request, None, response_sink, continuation, before_send)

    def stream(
        self, request: StructuredModelRequest[StructuredOutputT], *, consume: StreamConsumer,
        response_sink: ModelResponseSink | None = None,
        continuation: ModelInvocationContinuation | None = None,
        before_send: Callable[[ModelCapacityCheck | None], None] | None = None,
    ) -> StructuredModelResponse[StructuredOutputT]:
        return self._submit(request, consume, response_sink, continuation, before_send)

    def _submit(
        self, request: StructuredModelRequest[StructuredOutputT], consume: StreamConsumer | None,
        response_sink: ModelResponseSink | None, continuation: ModelInvocationContinuation | None,
        before_send: Callable[[ModelCapacityCheck | None], None] | None,
    ) -> StructuredModelResponse[StructuredOutputT]:
        with self._lock:
            if self._submitted:
                raise ModelSelectionUnavailable(self.info.route, "prepared_model_call_consumed")
            self._submitted = True
        if not self.info.fixed and request.kind != "tool_calling":
            raise ValueError("session model dispatch requires a native action request")
        if continuation is not None:
            continuation.validate_request(request)
            if any(attempt.route is not None and (
                    attempt.route.transport_id != self.info.route.transport_id
                    or attempt.route.route_id != self.info.route.route_id
                    or attempt.route.model_id != self.info.route.model_id
                    or attempt.route.explicit_effort != self.info.route.explicit_effort)
                   for attempt in (*continuation.previous_step_attempts, *continuation.attempts)):
                raise ModelSelectionUnavailable(self.info.route, "model_route_changed")
        client: StructuredModelClient = self._dispatch
        if self._trace_payload_policy is not None:
            client = ObservedStructuredModelClient(client, self._trace_payload_policy)
        if consume is None:
            return client.generate(request, continuation=continuation, response_sink=response_sink, before_send=before_send)

        closed = Event()

        def emit(chunk: ModelDelta | StreamUsage) -> None:
            # A timed-out worker may still archive a paid response. Do not reopen the caller's stream.
            if not closed.is_set():
                notify((consume,), chunk)

        self._dispatch.emit = emit
        finish = StreamFinish("aborted")
        try:
            response = client.generate(request, continuation=continuation, response_sink=response_sink, before_send=before_send)
            finish = StreamFinish("completed")
            return response
        except ModelRetryPending:
            finish = StreamFinish("retry_pending")
            raise
        except Exception:
            finish = StreamFinish("failed")
            raise
        finally:
            closed.set()
            self._dispatch.emit = None
            notify((consume,), finish)
