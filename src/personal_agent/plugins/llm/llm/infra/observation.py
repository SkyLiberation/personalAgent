"""Record model facts and observe complete calls without selecting a provider."""

from __future__ import annotations

import logging
from typing import Any, Callable, Protocol, TypeVar

from personal_agent.capabilities.contracts.model import (
    ModelAttemptRecord,
    ModelCapacityCheck,
    ModelInvocationContinuation,
    ModelInvocationRecorder,
    ModelResponseSink,
    StructuredModelClient,
    StructuredModelRequest,
    StructuredModelResponse,
    StructuredOutputT,
)
from personal_agent.capabilities.contracts.model_usage import (
    ModelUsageSample,
    summarize_model_usage,
)
from personal_agent.kernel.config_models import LangSmithConfig
from personal_agent.kernel.logging_utils import log_event

logger = logging.getLogger(__name__)


_RecordedFact = TypeVar("_RecordedFact")


def record_fact(callback: Callable[[_RecordedFact], None], fact: _RecordedFact) -> None:
    try:
        callback(fact)
    except Exception as exc:
        exc.model_response_recording_failed = True
        raise


def observe_attempt(sink: ModelResponseSink | None, fact: ModelAttemptRecord) -> None:
    if isinstance(sink, ModelInvocationRecorder):
        record_fact(sink.observe, fact)


def _report_usage_to_run_tree(
    response: StructuredModelResponse[Any],
    continuation: ModelInvocationContinuation | None = None,
) -> None:
    previous_ids = {
        record.attempt_id for record in continuation.response_records
    } if continuation else set()
    if response.response_records:
        summary = summarize_model_usage(
            record.usage for record in response.response_records if record.attempt_id not in previous_ids
        )
        counts = ModelUsageSample(input_tokens=summary.input_tokens.complete(summary.attempts),
                                  output_tokens=summary.output_tokens.complete(summary.attempts),
                                  total_tokens=summary.total_tokens.tokens)
    else:
        counts = ModelUsageSample(input_tokens=response.input_tokens, output_tokens=response.output_tokens,
                                  total_tokens=response.total_tokens)
    usage = counts.model_dump(exclude_none=True)
    if not usage:
        return
    try:
        from langsmith.run_helpers import get_current_run_tree

        run_tree = get_current_run_tree()
        if run_tree is not None:
            run_tree.set(usage_metadata=usage)
    except Exception:
        pass


class TracePayloadPolicy(Protocol):
    """Controls which model-call payload is exposed to the trace backend."""

    def inputs(self, values: dict[str, Any]) -> dict[str, Any]: ...

    def outputs(
        self,
        response: StructuredModelResponse[Any],
    ) -> dict[str, Any]: ...


class RedactedTracePayloadPolicy:
    """Expose structural metrics while removing prompt and response bodies."""

    def inputs(self, values: dict[str, Any]) -> dict[str, Any]:
        request = values.get("request")
        if not isinstance(request, StructuredModelRequest):
            return {}
        messages = request.messages
        return {
            "operation": request.operation,
            "version": request.version,
            "kind": request.kind,
            "output_transport": request.output_transport,
            "max_output_repairs": request.max_output_repairs,
            "output_type": request.output_type.__name__ if request.kind == "structured" else None,
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "message_count": len(messages),
            "message_roles": [str(message.get("role", "")) for message in messages],
            "message_chars": sum(
                len(str(message.get("content", ""))) for message in messages
            ),
            "action_names": [
                definition.name for definition in request.action_definitions
            ],
        }

    def outputs(
        self,
        response: StructuredModelResponse[Any],
    ) -> dict[str, Any]:
        return {
            "model": response.model,
            "latency_ms": response.latency_ms,
            "response_chars": len(response.content),
            "action_invocation_count": len(response.action_invocations),
            "input_tokens": response.input_tokens,
            "output_tokens": response.output_tokens,
            "total_tokens": response.total_tokens,
            "retry_attempts": response.retry_attempts,
            "retry_error_count": len(response.retry_errors),
        }


class FullTracePayloadPolicy:
    """Allow the trace backend to serialize the complete call boundary."""

    def inputs(self, values: dict[str, Any]) -> dict[str, Any]:
        request = values.get("request")
        if not isinstance(request, StructuredModelRequest):
            return values
        return {
            "operation": request.operation,
            "version": request.version,
            "kind": request.kind,
            "output_transport": request.output_transport,
            "max_output_repairs": request.max_output_repairs,
            "messages": request.messages,
            "output_type": request.output_type.__name__ if request.kind == "structured" else None,
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "action_definitions": [
                definition.model_dump(mode="json")
                for definition in request.action_definitions
            ]
            or None,
            "action_choice": request.action_choice,
            "response_format": request.response_format,
        }

    def outputs(
        self,
        response: StructuredModelResponse[Any],
    ) -> dict[str, Any]:
        out: dict[str, Any] = {
            "content": response.content,
            "model": response.model,
            "latency_ms": response.latency_ms,
            "input_tokens": response.input_tokens,
            "output_tokens": response.output_tokens,
            "total_tokens": response.total_tokens,
            "retry_attempts": response.retry_attempts,
            "retry_errors": response.retry_errors,
        }
        if response.value is not None:
            out["value"] = response.value.model_dump(mode="json")
        if response.action_invocations:
            out["action_invocations"] = [
                invocation.model_dump(mode="json")
                for invocation in response.action_invocations
            ]
        return out


def trace_payload_policy(config: LangSmithConfig) -> TracePayloadPolicy | None:
    if not config.enabled:
        return None
    return FullTracePayloadPolicy() if config.upload_inputs else RedactedTracePayloadPolicy()


class ObservedStructuredModelClient:
    """Decorator adding tracing without changing application callers."""

    def __init__(
        self,
        delegate: StructuredModelClient,
        payload_policy: TracePayloadPolicy,
    ) -> None:
        self._delegate = delegate
        self._payload_policy = payload_policy

    def measure_capacity(self, request: StructuredModelRequest[Any]) -> ModelCapacityCheck | None:
        return self._delegate.measure_capacity(request)

    def generate(
        self,
        request: StructuredModelRequest[StructuredOutputT],
        *,
        response_sink: ModelResponseSink | None = None,
        continuation: ModelInvocationContinuation | None = None,
        before_send: Callable[[ModelCapacityCheck | None], None] | None = None,
    ) -> StructuredModelResponse[StructuredOutputT]:
        trace_options: dict[str, Any] = {}
        try:
            from langsmith import traceable

            traced = traceable(
                name="llm.structured_response",
                run_type="llm",
                process_inputs=self._payload_policy.inputs,
                process_outputs=self._payload_policy.outputs,
            )(self._delegate.generate)
            trace_options["langsmith_extra"] = {
                "name": f"llm.{request.operation}",
                "metadata": {
                    "prompt_name": request.operation,
                    "prompt_version": request.version,
                    "output_type": request.output_type.__name__ if request.kind == "structured" else None,
                },
            }
        except Exception:
            traced = self._delegate.generate

        try:
            response = traced(
                request,
                response_sink=response_sink,
                continuation=continuation,
                before_send=before_send,
                **trace_options,
            )
            _report_usage_to_run_tree(response, continuation)
            log_event(
                logger,
                logging.INFO,
                "llm.parse",
                prompt_name=request.operation,
                prompt_version=request.version,
                model=response.model,
                parse_schema=request.output_type.__name__ if request.kind == "structured" else None,
                parse_ok=True,
                latency_ms=response.latency_ms,
                retry_attempts=response.retry_attempts,
                retry_error_count=len(response.retry_errors),
            )
            return response
        except Exception as exc:
            log_event(
                logger,
                logging.WARNING,
                "llm.parse",
                prompt_name=request.operation,
                prompt_version=request.version,
                parse_schema=request.output_type.__name__ if request.kind == "structured" else None,
                parse_ok=False,
                parse_error=str(exc)[:500],
            )
            raise
