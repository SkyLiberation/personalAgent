"""Typed model ports and OpenAI-compatible adapters.

The ``StructuredModelClient`` port is the only LLM dependency application code
is allowed to hold. Provider/model structured-output capabilities are selected
at composition time: ``StrictJsonSchemaAdapter`` uses
native strict ``json_schema`` while ``JsonObjectStructuredAdapter`` uses JSON
mode plus the same Pydantic contract in the prompt. Application code is unaware
of that transport distinction.

The adapter owns only Provider calls, extraction, and request-bounded repair of a
malformed Provider protocol response. It never authorizes an action or invents
Application semantics. The adapter emits the complete response and its usage
before decoding. Optional trace export wraps the client.
"""

from __future__ import annotations
from copy import deepcopy
from concurrent.futures import Future
from contextlib import contextmanager

import json
import logging
import os
from dataclasses import dataclass, replace
from threading import Thread
from time import sleep
from typing import Any, Callable, Iterable, Protocol, TypeVar
from urllib.parse import urlparse
from uuid import uuid4

import httpx
from openai import APIError, APITimeoutError, OpenAI
from openai.lib.streaming.chat import ChatCompletionStreamState
from openai.types.chat import ChatCompletionChunk
from pydantic import BaseModel, ValidationError
from personal_agent.kernel.llm_schemas import native_output_parameters

from personal_agent.capabilities.contracts.model import (
    ModelActionDefinition,
    ModelActionInvocation,
    ModelInvocationContinuation,
    ModelAttemptRecord,
    ModelCallIntent,
    ModelDecodeStatus,
    ModelDispatchRoute,
    ModelHistoryRefused,
    ModelSelectionUnavailable,
    ModelInvocationRecorder,
    ModelResponseRecord,
    ModelResponseSink,
    ModelStreamProtocolFailure,
    ModelRuntimeFeedback,
    ModelUserHistoryMessage,
    ModelToolExchange,
    ModelToolResult,
    ModelCapacityRefused,
    ModelCapacityCheck,
    ModelInvocationUnavailable,
    ProviderFailureDiagnostics,
    StructuredModelClient,
    StructuredModelRequest,
    StructuredModelResponse,
    StructuredOutputFailure,
    StructuredOutputT,
)
from personal_agent.capabilities.contracts.model_usage import ModelUsageSample, summarize_model_usage
from personal_agent.capabilities.model_resolution import ModelInvocationDenied, model_call_intent
from personal_agent.infra.model_history_wire import encode_runtime_feedback, encode_tool_exchange
from personal_agent.infra.model_response import (
    _restore_provider_response,
    _extract_action_invocations,
    _require_chat_choices,
    _structured_chat_message,
)
from personal_agent.infra.model_capacity import check_model_capacity
from personal_agent.infra.model_transport import (
    ModelTransportAttempt,
    clean_provider_diagnostic,
    model_http_client,
    model_transport_snapshot,
    provider_exception_chain,
)
from personal_agent.kernel.config_models import (
    LangSmithConfig,
    OpenAIConfig,
    StructuredConfig,
)
from personal_agent.kernel.llm_schemas import structured_response_format
from personal_agent.kernel.logging_utils import log_event
from personal_agent.kernel.model_provider import ModelProviderPolicy
from personal_agent.infra.model_providers import build_provider_policy
from personal_agent.kernel.prompts import DEFAULT_PROMPTS
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.structured_parse import parse_structured

logger = logging.getLogger(__name__)


class _ModelDispatchRequired(Exception):
    """The recorded originals ended before the logical invocation settled."""


_RecordedFact = TypeVar("_RecordedFact", ModelAttemptRecord, ModelResponseRecord)


def _record_fact(callback: Callable[[_RecordedFact], None], fact: _RecordedFact) -> None:
    try:
        callback(fact)
    except Exception as exc:
        exc.model_response_recording_failed = True
        raise


def _observe_attempt(sink: ModelResponseSink | None, fact: ModelAttemptRecord) -> None:
    if isinstance(sink, ModelInvocationRecorder):
        _record_fact(sink.observe, fact)


@dataclass(slots=True)
class _DecodeOutcome:
    status: ModelDecodeStatus = "decoded"


@contextmanager
def _decoding(sink: ModelResponseSink | None, original: ModelResponseRecord):
    outcome = _DecodeOutcome()
    try:
        yield outcome
    except StructuredOutputFailure:
        outcome.status = "invalid"
        raise
    except Exception:
        outcome.status = "error"
        raise
    finally:
        _observe_attempt(sink, ModelAttemptRecord(attempt_id=original.attempt_id, decode_status=outcome.status))


@dataclass(frozen=True, slots=True)
class _ProviderCompletion:
    payload: Any
    stream_protocol_failures: tuple[ModelStreamProtocolFailure, ...] = ()


def _meaningful_delta(delta: Any) -> bool:
    if any(isinstance(value, str) and value for value in (
        delta.content, getattr(delta, "reasoning_content", None), getattr(delta, "reasoning", None),
    )):
        return True
    calls = [call.function for call in delta.tool_calls or () if call.function is not None]
    if delta.function_call:
        calls.append(delta.function_call)
    return any(call.name or call.arguments for call in calls)


def _aggregate_chat_chunks(chunks: Iterable[ChatCompletionChunk], attempt: ModelTransportAttempt) -> _ProviderCompletion:
    """Keep role structural on SDK consumption copies and retain sticky errors."""
    state = ChatCompletionStreamState(response_format={"type": "text"}, input_tools=[])
    first_roles: dict[int, str] = {}
    seen_choices: set[int] = set()
    failures: dict[int, ModelStreamProtocolFailure] = {}
    legal_roles = frozenset({"developer", "system", "user", "assistant", "tool"})
    for chunk in chunks:
        if chunk.object != "chat.completion.chunk":
            continue
        if any(_meaningful_delta(choice.delta) for choice in chunk.choices):
            attempt.observe_delta()
        if any(choice.finish_reason for choice in chunk.choices):
            attempt.terminal_frame_ms = attempt.elapsed_ms()
        choices = []
        copied = False
        for choice in chunk.choices:
            index = choice.index
            seen_choices.add(index)
            role = choice.delta.role
            if role is None:
                choices.append(choice)
                continue
            role_json = json.dumps(role, ensure_ascii=False, separators=(",", ":"))
            first_role = first_roles.get(index)
            if first_role is None:
                first_roles[index] = role_json
            valid = isinstance(role, str) and role in legal_roles
            if index not in failures:
                if not valid:
                    failures[index] = ModelStreamProtocolFailure(
                        choice_index=index, reason="role_invalid",
                        observed_role_values_json=(role_json,),
                    )
                elif first_role is not None and first_role != role_json:
                    failures[index] = ModelStreamProtocolFailure(
                        choice_index=index, reason="role_conflict",
                        observed_role_values_json=(first_role, role_json),
                    )
            if valid and first_role == role_json:
                delta = choice.delta.model_copy(update={"role": None})
                delta.model_fields_set.discard("role")
                choices.append(choice.model_copy(update={"delta": delta}))
                copied = True
            else:
                choices.append(choice)
        consumed = chunk.model_copy(update={"choices": choices}) if copied else chunk
        # Use the same SDK state/events as ChatCompletionStream, after changing
        # only the repeated role field on this consumption copy.
        for _ in state.handle_chunk(consumed):
            pass
    for index in sorted(seen_choices):
        if index not in first_roles:
            failures.setdefault(index, ModelStreamProtocolFailure(
                choice_index=index, reason="role_missing",
            ))
    return _ProviderCompletion(
        payload=state.current_completion_snapshot,
        stream_protocol_failures=tuple(failures[index] for index in sorted(failures)),
    )


class ModelCallDeadlineExceeded(ModelInvocationUnavailable, TimeoutError):
    """A provider call exceeded its configured wall-clock deadline."""

    def __init__(self, message: str, *, operation: str, attempt_id: str) -> None:
        self.message = message
        super().__init__(
            operation,
            "provider_timeout",
            retryable=True,
            attempt_id=attempt_id,
        )
        self.args = (message,)


def _close_provider_client(client: OpenAI) -> None:
    close = getattr(client, "close", None)
    if not callable(close):
        return
    try:
        close()
    except Exception:
        logger.debug("failed to close model provider client", exc_info=True)


def _run_with_deadline(
    call: Callable[[], Any],
    *,
    client: OpenAI,
    operation: str,
    timeout_seconds: float,
    attempt: ModelTransportAttempt,
    on_dispatch: Callable[[], None],
    on_timeout: Callable[[], None],
    on_late: Callable[[Future], None],
) -> Any:
    """Bound total provider time, including endpoints that drip response bytes.

    httpx timeouts limit individual connect/read/write/pool operations. They do
    not cap total response time, so a broken endpoint can keep a request alive
    indefinitely by sending one chunk before each read timeout. The adapter owns
    this transport fact and enforces the configured deadline around the complete
    SDK call.
    """
    outcome: Future = Future()
    # Release the socket before a detached callback waits on a busy Turn writer.
    outcome.add_done_callback(lambda _: _close_provider_client(client))

    def invoke() -> None:
        try:
            outcome.set_result(call())
        except BaseException as exc:
            attempt.finish()
            outcome.set_exception(exc)

    worker = Thread(
        target=invoke,
        name=f"model-provider-{operation}",
        daemon=True,
    )
    attempt.enter()
    try:
        on_dispatch()
    except Exception:
        _close_provider_client(client)
        raise
    worker.start()
    remaining = max(0, timeout_seconds - attempt.elapsed_ms() / 1000)
    attempt.provider_finished.wait(remaining)
    if attempt.finished_at is None or attempt.finished_at > attempt.started + timeout_seconds:
        # Permit a late response for one more configured transport interval.
        # Dripping bytes forever cannot keep a detached socket alive.
        def bound_late_stream() -> None:
            remaining_drain = max(0, 2 * timeout_seconds - attempt.elapsed_ms() / 1000)
            if not attempt.provider_finished.wait(remaining_drain):
                _close_provider_client(client)

        Thread(target=bound_late_stream, name=f"model-provider-drain-{operation}", daemon=True).start()
        on_timeout()
        outcome.add_done_callback(on_late)
        raise ModelCallDeadlineExceeded(
            f"{operation} provider call exceeded {timeout_seconds:g}s wall-clock deadline",
            operation=operation,
            attempt_id=attempt.attempt_id,
        )
    return outcome.result()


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


class OpenAIModelClient:
    """OpenAI-compatible SDK calls and bounded protocol repair.

    Concrete adapters build structured requests. Response normalization lives
    in ``model_response``; this adapter applies typed validation and owns text,
    native action and streaming transport. It emits local repair diagnostics;
    the optional observability decorator handles external tracing.
    """

    def __init__(
        self,
        config: OpenAIConfig | StructuredConfig,
        *,
        model_override: str | None = None,
        provider_policy: ModelProviderPolicy | None = None,
        prompts: PromptCatalog = DEFAULT_PROMPTS,
        route: ModelDispatchRoute | None = None,
        authorize_dispatch: Callable[[ModelCallIntent], None] | None = None,
        replay_record: ModelResponseRecord | None = None,
        trust_environment: bool = True,
    ) -> None:
        self._config = config
        self._prompts = prompts
        self._model_override = model_override
        self._route = route
        self._authorize_dispatch = authorize_dispatch
        self._replay_record = replay_record
        self._trust_environment = trust_environment
        self._provider_policy = provider_policy if provider_policy is not None else build_provider_policy(
            base_url=f"https://{self._provider_host}",
            provider=config.provider,
        )

    # -- shared helpers --------------------------------------------------

    @property
    def _resolved_model(self) -> str:
        return self._model_override or self._config.model

    @property
    def _provider_host(self) -> str:
        if self._replay_record is not None:
            return self._replay_record.provider_host
        # Match the SDK endpoint resolution before any protocol binding. The
        # response's model name may be a resolved snapshot of our request alias.
        endpoint = self._config.base_url or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1"
        return urlparse(endpoint).hostname or ""

    @property
    def _transport_id(self) -> str | None:
        if self._route is not None:
            return self._route.transport_id
        return self._replay_record.transport_id if self._replay_record is not None else None

    def _client(self, attempt: ModelTransportAttempt) -> OpenAI:
        return OpenAI(
            api_key=self._config.api_key,
            base_url=self._config.base_url,
            timeout=self._config.timeout_seconds,
            max_retries=0,
            http_client=model_http_client(
                api_key=self._config.api_key, timeout=self._config.timeout_seconds,
                attempt=attempt, follow_redirects=self._route is None, trust_environment=self._trust_environment,
            ),
        )

    def _chat_kwargs(
        self,
        request: StructuredModelRequest[Any],
        *,
        stream: bool = False,
    ) -> dict[str, Any]:
        model = self._resolved_model
        messages = []
        cursor = 0
        host = self._provider_host
        for exchange in request.model_history:
            position = (len(request.messages) if exchange.before_message_index is None
                        else exchange.before_message_index)
            messages.extend(request.messages[cursor:position])
            cursor = position
            messages.extend({"role": "system", "content": content} for content in exchange.context_before)
            if isinstance(exchange, ModelRuntimeFeedback):
                messages.append(encode_runtime_feedback(exchange, prompts=self._prompts))
                continue
            if isinstance(exchange, ModelUserHistoryMessage):
                messages.append({"role": "user", "content": exchange.user_text})
                continue
            if self._route is None and (exchange.assistant.provider_host != host or exchange.assistant.model != model):
                raise ModelCapacityRefused(request.operation, "capacity_profile_mismatch")
            messages.extend(encode_tool_exchange(
                exchange, provider_host=host, model=model, operation=request.operation,
                permit_native=exchange.assistant.transport_id == self._transport_id,
            ))
        messages.extend(request.messages[cursor:])
        kwargs: dict[str, Any] = {"model": model, "messages": messages}
        if stream:
            kwargs["stream"] = True
            kwargs["stream_options"] = {"include_usage": True}
        kwargs["temperature"] = request.temperature
        output_limit = self._request_output_limit(request)
        if output_limit is not None:
            kwargs["max_tokens"] = output_limit
        if request.kind == "text" and request.response_format is not None:
            response_format = deepcopy(request.response_format)
            if response_format.get("type") == "json_schema":
                declaration = response_format["json_schema"]
                declaration["schema"] = self._prompts.localize_schema(declaration["schema"])
            kwargs["response_format"] = response_format
        if request.kind == "tool_calling":
            kwargs["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": definition.name,
                        "description": self._prompts.localize_metadata(definition.description),
                        "parameters": self._prompts.localize_schema(definition.input_schema),
                        "strict": definition.strict,
                    },
                }
                for definition in request.action_definitions
            ]
            if request.action_choice is not None:
                kwargs["tool_choice"] = request.action_choice
        effort = request.reasoning_effort
        if self._route is not None:
            if effort is not None and effort != self._route.effective_effort:
                raise ValueError("request effort does not match the prepared session model")
            effort = self._route.effective_effort
        if effort is not None:
            kwargs["reasoning_effort"] = effort
        if request.extra_body is not None:
            if self._route is not None and {"reasoning_effort", "thinking"}.intersection(request.extra_body):
                raise ValueError("session model effort and thinking mode must come from the prepared route")
            kwargs["extra_body"] = request.extra_body
        defaults = self._config.extra_body if model == self._config.model else {}
        kwargs = self._provider_policy.prepare_chat_parameters(kwargs, defaults=defaults)
        if (self._route is not None and self._provider_policy.requires_reasoning_history(kwargs)
                and any(message.get("role") == "assistant" and not isinstance(message.get("reasoning_content"), str)
                        for message in messages)):
            raise ModelHistoryRefused(request.operation, "目标模型要求历史 assistant 消息携带原生推理内容")
        return kwargs

    def _request_output_limit(self, request: StructuredModelRequest[Any]) -> int | None:
        limit = request.max_tokens
        capacity = self._config.capacity
        if self._route is not None and capacity is not None:
            return capacity.max_output_tokens if limit is None else min(limit, capacity.max_output_tokens)
        return limit

    @staticmethod
    def _default_value(request: StructuredModelRequest[Any]) -> Any:
        try:
            return request.output_type()  # type: ignore[call-arg]
        except Exception:
            return None

    def measure_capacity(self, request: StructuredModelRequest[Any]) -> ModelCapacityCheck | None:
        """Share final chat serialization and the existing hard-capacity owner, without network IO."""
        if self._config.capacity is None and self._route is None:
            return None
        if request.kind == "structured":
            schema = self._prompts.localize_schema(request.output_type.model_json_schema())
            kwargs = self._chat_kwargs(self._initial_structured_request(request, schema), stream=True)
        else:
            kwargs = self._chat_kwargs(request, stream=request.kind == "tool_calling")
        if capacity := self._config.capacity:
            return check_model_capacity(operation=request.operation, provider_host=self._provider_host,
                model=self._resolved_model, kwargs=kwargs, capacity=capacity)
        return None

    def _provider_unavailable(
        self,
        operation: str,
        exc: Exception,
        attempt_id: str,
    ) -> ModelInvocationUnavailable:
        status_code = getattr(exc, "status_code", None)
        retryable = (
            status_code in {408, 409, 429} or status_code is None or status_code >= 500
        )
        category = "provider_transport"
        if isinstance(exc, (APITimeoutError, httpx.TimeoutException)):
            category = "provider_timeout"
        elif status_code is not None and status_code < 500:
            category = "provider_rejected"
        return ModelInvocationUnavailable(
            operation,
            category,
            model=self._resolved_model,
            provider_host=self._provider_host,
            status_code=status_code,
            retryable=retryable,
            diagnostics=self._provider_diagnostics(exc),
            attempt_id=attempt_id,
        )

    def _provider_diagnostics(
        self, exc: Exception
    ) -> ProviderFailureDiagnostics | None:
        body = getattr(exc, "body", None)
        envelope = body if isinstance(body, dict) else {}
        detail = envelope.get("error", envelope)
        detail = detail if isinstance(detail, dict) else {}
        response = getattr(exc, "response", None)
        headers = response.headers if response is not None else {}

        def clean(value: object) -> str | None:
            return clean_provider_diagnostic(value, self._config.api_key)

        transport = model_transport_snapshot(exc)
        diagnostics = ProviderFailureDiagnostics(
            error_code=clean(detail.get("code")),
            error_type=clean(detail.get("type")),
            message=clean(detail.get("message")),
            request_id=clean(
                getattr(exc, "request_id", None)
                or envelope.get("request_id")
                or headers.get("x-request-id")
                or (transport.provider_request_id if transport else None)
            ),
            retry_after=clean(headers.get("retry-after") or (transport.retry_after if transport else None)),
            exception_chain=provider_exception_chain(exc, self._config.api_key),
            transport=transport,
        )
        return diagnostics if diagnostics.model_dump(exclude_none=True, exclude_defaults=True) else None

    def _check_send_capacity(
        self,
        operation: str,
        kwargs: dict[str, Any],
    ) -> ModelCapacityCheck | None:
        capacity = self._config.capacity
        if capacity is not None:
            try:
                check = check_model_capacity(
                    operation=operation,
                    provider_host=self._provider_host,
                    model=self._resolved_model,
                    kwargs=kwargs,
                    capacity=capacity,
                )
            except ModelCapacityRefused as exc:
                log_event(
                    logger,
                    logging.WARNING,
                    "llm.capacity.refused",
                    operation=operation,
                    reason_code=exc.reason_code,
                    capacity_check=exc.check.model_dump(mode="json")
                    if exc.check
                    else None,
                )
                raise
            log_event(
                logger,
                logging.INFO,
                "llm.capacity.accepted",
                capacity_check=check.model_dump(mode="json"),
            )
            return check
        return None

    # -- complete-response entrypoint ----------------------------------

    def generate(
        self,
        request: StructuredModelRequest[StructuredOutputT],
        *,
        response_sink: ModelResponseSink | None = None,
        continuation: ModelInvocationContinuation | None = None,
        before_send: Callable[[], None] | None = None,
        dispatch_adapter: Callable[[], OpenAIModelClient] | None = None,
    ) -> StructuredModelResponse[StructuredOutputT]:
        invocation = continuation or ModelInvocationContinuation.for_request(
            request, invocation_id=uuid4().hex
        )
        invocation.validate_request(request)
        for record in invocation.response_records:
            if (
                record.provider_host != self._provider_host
                or record.requested_model != self._resolved_model
                or record.transport_id != self._transport_id
            ):
                raise ValueError("model continuation provider binding mismatch")
        records = list(invocation.response_records)
        errors: list[str] = []
        exchanges: list[ModelToolExchange] = []
        try:
            if request.kind == "structured":
                return self._generate_structured(
                    request, invocation, records, errors, exchanges, response_sink,
                    before_send,
                )
            return self._generate_chat(
                request, invocation, records, errors, exchanges, response_sink,
                before_send, dispatch_adapter,
            )
        except Exception as exc:
            # Recording failures are local errors and keep their original type.
            # Completed originals remain available even when no decode happened.
            if records:
                exc.response = self._response(
                    request, records, retry_errors=errors,
                    protocol_exchanges=exchanges,
                )
            raise

    def _sdk_completion(
        self, client: OpenAI, operation: str, kwargs: dict[str, Any], attempt: ModelTransportAttempt,
    ) -> _ProviderCompletion:
        try:
            if kwargs.get("stream"):
                with client.chat.completions.create(**kwargs) as stream:
                    return _aggregate_chat_chunks(stream, attempt)
            return _ProviderCompletion(payload=client.chat.completions.create(**kwargs))
        except (APIError, httpx.TransportError) as exc:
            raise self._provider_unavailable(operation, exc, attempt.attempt_id) from exc

    def _receive_response(
        self,
        request: StructuredModelRequest[Any],
        chat_request: StructuredModelRequest[Any],
        invocation: ModelInvocationContinuation,
        records: list[ModelResponseRecord],
        response_sink: ModelResponseSink | None,
        before_send: Callable[[], None] | None,
        *,
        structured: bool,
    ) -> Any:
        kwargs = self._chat_kwargs(chat_request, stream=structured or request.kind == "tool_calling")
        capacity = self._check_send_capacity(request.operation, kwargs)
        if before_send is not None:
            try:
                before_send()
            except Exception as exc:
                exc.model_before_send_failed = True
                raise
        if self._authorize_dispatch is not None:
            intent = model_call_intent(request, invocation.invocation_id).model_copy(
                update={"max_output_tokens": self._request_output_limit(request)}
            )
            self._authorize_dispatch(intent)
        attempt = ModelTransportAttempt()
        client = self._client(attempt)

        def observe(**facts: Any) -> None:
            _observe_attempt(response_sink, ModelAttemptRecord(
                attempt_id=attempt.attempt_id, route=self._route, **facts,
            ))

        def receive(record: ModelResponseRecord) -> None:
            if response_sink is not None:
                _record_fact(response_sink, record)

        def invoke() -> ModelResponseRecord:
            completion = self._sdk_completion(client, request.operation, kwargs, attempt)
            elapsed = attempt.elapsed_ms()
            attempt.finish()  # Archival is required local IO, outside the provider deadline.
            response = completion.payload
            payload = response.model_dump(mode="json", exclude_unset=True) if isinstance(response, BaseModel) else response
            record = ModelResponseRecord.from_payload_json(
                invocation_id=invocation.invocation_id, attempt_id=attempt.attempt_id, operation=request.operation,
                request_digest=invocation.request_digest, context_projection_ref=request.context_projection_ref,
                provider_host=self._provider_host, requested_model=self._resolved_model,
                transport_id=self._transport_id,
                payload_json=json.dumps(payload, ensure_ascii=False, separators=(",", ":")), latency_ms=elapsed,
                first_byte_ms=attempt.first_byte_ms, first_delta_ms=attempt.first_delta_ms, last_delta_ms=attempt.last_delta_ms,
                terminal_frame_ms=attempt.terminal_frame_ms,
                stream_protocol_failures=completion.stream_protocol_failures,
            )
            if isinstance(response_sink, ModelInvocationRecorder):
                _record_fact(response_sink.archive, record)
            return record

        def execute() -> ModelResponseRecord:
            try:
                return invoke()
            except Exception as exc:
                attempt.finish()
                archive_failure = getattr(exc, "model_response_recording_failed", False)
                transport_error = exc.category if isinstance(exc, ModelInvocationUnavailable) else "provider_transport"
                exc.attempt_failure = ModelAttemptRecord(
                    attempt_id=attempt.attempt_id, dispatched=True, original_write_failed=archive_failure,
                    transport_error=None if archive_failure else transport_error,
                    elapsed_ms=None if archive_failure else attempt.elapsed_ms(), first_byte_ms=attempt.first_byte_ms,
                    first_delta_ms=attempt.first_delta_ms, last_delta_ms=attempt.last_delta_ms,
                    terminal_frame_ms=attempt.terminal_frame_ms,
                )
                raise

        def settle_late(outcome: Future) -> None:
            failure = outcome.exception()
            if failure is None:
                receive(outcome.result())
            elif observed := getattr(failure, "attempt_failure", None):
                _observe_attempt(response_sink, observed)
            else:
                logger.error("late model attempt could not be archived", exc_info=failure)

        try:
            observe(capacity=capacity)
        except Exception:
            _close_provider_client(client)
            raise
        try:
            record = _run_with_deadline(
                execute, client=client, operation=request.operation, timeout_seconds=self._config.timeout_seconds,
                attempt=attempt, on_dispatch=lambda: observe(dispatched=True, dispatched_at=attempt.dispatched_at,
                    transport_retry=invocation.next_dispatch_is_transport_retry and len(records) == len(invocation.response_records)),
                on_timeout=lambda: observe(caller_timed_out=True, caller_deadline_ms=self._config.timeout_seconds * 1000,
                                           first_delta_ms=attempt.first_delta_ms),
                on_late=settle_late,
            )
        except Exception as exc:
            if observed := getattr(exc, "attempt_failure", None):
                _observe_attempt(response_sink, observed)
            raise
        receive(record)
        records.append(record)
        return _restore_provider_response(record)

    def _response(
        self,
        request: StructuredModelRequest[Any],
        records: list[ModelResponseRecord],
        *,
        value: Any = None,
        content: str | None = None,
        action_invocations: tuple[ModelActionInvocation, ...] = (),
        retry_errors: list[str] | None = None,
        protocol_exchanges: list[ModelToolExchange] | None = None,
    ) -> StructuredModelResponse[Any]:
        if content is None:
            raw = records[-1].raw_response if records else None
            choices = raw.get("choices") if isinstance(raw, dict) else None
            message = choices[0].get("message") if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
            body = message.get("content") if isinstance(message, dict) else None
            content = body if isinstance(body, str) else ""
        return StructuredModelResponse(
            value=value,
            model=records[-1].model if records else self._resolved_model,
            latency_ms=0,
            content=content,
            response_records=tuple(records),
            action_invocations=action_invocations,
            assistant_message=records[-1].assistant_message if records else None,
            retry_attempts=max(0, len(records) - 1),
            retry_errors=list(retry_errors or []),
            protocol_exchanges=tuple(protocol_exchanges or ()),
        )

    def _check_complete_response(
        self, request: StructuredModelRequest[Any], response: Any,
        *, stream_protocol_failures: tuple[ModelStreamProtocolFailure, ...] = (),
    ) -> None:
        try:
            choices = _require_chat_choices(response)
        except (AttributeError, RuntimeError) as exc:
            raise StructuredOutputFailure(
                request.operation, str(exc)
            ) from exc
        if any(getattr(choice, "finish_reason", None) == "content_filter"
               for choice in choices):
            raise ModelInvocationUnavailable(
                request.operation, "provider_rejected",
                model=self._resolved_model, provider_host=self._provider_host,
                retryable=False,
                diagnostics=ProviderFailureDiagnostics(error_type="content_filter"),
                provider_response_complete=True,
            )
        if any(getattr(choice, "finish_reason", None) == "length"
               for choice in choices):
            raise StructuredOutputFailure(
                request.operation,
                "provider response was truncated (finish_reason=length)",
            )
        if any(not getattr(choice, "finish_reason", None) for choice in choices):
            raise StructuredOutputFailure(
                request.operation,
                "provider response is incomplete: missing terminal finish_reason",
            )
        if any(getattr(choice, "message", None) is None for choice in choices):
            raise StructuredOutputFailure(
                request.operation, "invalid provider response: missing assistant message"
            )
        if stream_protocol_failures:
            first = stream_protocol_failures[0]
            raise StructuredOutputFailure(
                request.operation,
                f"provider stream role protocol failed at choice {first.choice_index}: {first.reason}",
            )
        if any(getattr(choice.message, "role", None) != "assistant" for choice in choices):
            raise StructuredOutputFailure(
                request.operation, "provider response requires the original assistant role"
            )

    def _native_output_request(self, request: StructuredModelRequest[Any]) -> StructuredModelRequest[Any]:
        output = ModelActionDefinition(
            name="structured_output", kind="tool", target_name=request.operation,
            description=self._prompts.get("structured.native_output.description").template,
            input_schema=native_output_parameters(request.output_type), strict=False,
        )
        return replace(request, kind="tool_calling", output_transport=None,
                       action_choice="required", action_definitions=(output,))

    def _initial_structured_request(
        self, request: StructuredModelRequest[StructuredOutputT], schema: dict[str, Any],
    ) -> StructuredModelRequest[StructuredOutputT]:
        if request.output_transport == "native_tool":
            return self._native_output_request(request)
        if request.output_transport == "prompted_json":
            instruction, prompt_metadata = _schema_instruction(schema, parse_error=None, prompts=self._prompts)
            return replace(
                request, kind="text", output_transport=None, response_format=None,
                messages=[instruction, *request.messages],
                metadata={**request.metadata, **prompt_metadata},
            )
        return self._structured_chat_request(request, schema, parse_error=None)

    def _generate_structured(
        self,
        request: StructuredModelRequest[StructuredOutputT],
        invocation: ModelInvocationContinuation,
        records: list[ModelResponseRecord],
        errors: list[str],
        exchanges: list[ModelToolExchange],
        response_sink: ModelResponseSink | None,
        before_send: Callable[[], None] | None,
    ) -> StructuredModelResponse[StructuredOutputT]:
        schema = self._prompts.localize_schema(request.output_type.model_json_schema())
        native = request.output_transport == "native_tool"
        chat_request = self._initial_structured_request(request, schema)
        output_definition = chat_request.action_definitions[0] if native else None
        for repair in range(request.max_output_repairs + 1):
            if repair < len(records):
                response = _restore_provider_response(records[repair])
            else:
                if request.output_transport == "prompted_json":
                    for extra in (self._config.extra_body, request.extra_body):
                        if extra and {"tools", "tool_choice", "response_format"}.intersection(extra):
                            raise ValueError("prompted JSON cannot use tool or response format extra_body fields")
                response = self._receive_response(
                    request, chat_request, invocation, records, response_sink,
                    before_send,
                    structured=True,
                )
            # The sink has already committed this complete original.
            with _decoding(response_sink, records[repair]) as outcome:
                try:
                    self._check_complete_response(
                        request, response,
                        stream_protocol_failures=records[repair].stream_protocol_failures,
                    )
                    if native:
                        content, parsed, parse_error = self._parse_native_output(
                            request, response
                        )
                    else:
                        content, parsed, parse_error = self._parse_typed_response(
                            request, response, latency_ms=records[repair].latency_ms
                        )
                except StructuredOutputFailure as exc:
                    if not native:
                        raise
                    content, parsed, parse_error = "", None, str(exc)
                if parse_error is not None:
                    outcome.status = "invalid"
            if parse_error is None:
                if repair != len(records) - 1:
                    raise ValueError("model continuation contains responses after valid output")
                return self._response(
                    request, records, value=parsed, content=content,
                    retry_errors=errors, protocol_exchanges=exchanges,
                )
            if repair == request.max_output_repairs:
                raise StructuredOutputFailure(request.operation, parse_error)
            errors.append(parse_error)
            chat_request, exchange = self._structured_repair_request(
                chat_request, schema, parse_error, records[repair],
                output_definition=output_definition,
            )
            if exchange is not None:
                exchanges.append(exchange)
            if repair >= len(invocation.response_records):
                log_event(
                    logger, logging.WARNING, "llm.structured_schema_repair",
                    operation=request.operation, version=request.version,
                    parse_error=parse_error[:500],
                )
        raise AssertionError("structured repair loop must return or raise")

    def _structured_repair_request(
        self,
        request: StructuredModelRequest[StructuredOutputT],
        schema: dict[str, Any],
        parse_error: str,
        record: ModelResponseRecord,
        *,
        output_definition: ModelActionDefinition | None = None,
    ) -> tuple[StructuredModelRequest[StructuredOutputT], ModelToolExchange | None]:
        if output_definition is not None:
            if request.action_definitions != (output_definition,):
                raise ValueError("native output repair declaration mismatch")
            instruction, prompt_metadata = _native_output_repair_instruction(
                output_definition, parse_error, prompts=self._prompts
            )
        else:
            instruction, prompt_metadata = _schema_repair_instruction(schema, parse_error, prompts=self._prompts)
        assistant = record.assistant_message
        exchange = None
        messages = list(request.messages)
        history = request.model_history
        if assistant is not None and assistant.call_ids:
            exchange = ModelToolExchange(
                assistant=assistant,
                results=tuple(
                    ModelToolResult(call_id=call_id, content=instruction["content"])
                    for call_id in assistant.call_ids
                ),
            )
            history = (*history, exchange)
        else:
            if assistant is not None:
                messages.append(assistant.payload)
            else:
                messages.append({
                    "role": "user",
                    "content": self._prompts.render(
                        "structured.repair.raw_output",
                        raw_output=json.dumps(record.raw_response, ensure_ascii=False, separators=(",", ":")),
                    ),
                })
            messages.append(instruction)
        return replace(
            request, messages=messages, model_history=history,
            metadata={**request.metadata, **prompt_metadata},
        ), exchange

    def _structured_chat_request(
        self,
        request: StructuredModelRequest[StructuredOutputT],
        schema: dict[str, Any],
        *,
        parse_error: str | None,
    ) -> StructuredModelRequest[StructuredOutputT]:
        raise RuntimeError(
            "structured requests require an explicit structured-output adapter"
        )

    def _parse_native_output(
        self,
        request: StructuredModelRequest[StructuredOutputT],
        response: Any,
    ) -> tuple[str, StructuredOutputT | None, str | None]:
        try:
            message = _require_chat_choices(response)[0].message
            calls = _extract_action_invocations(message, request)
            if len(calls) != 1 or calls[0].name != "structured_output":
                raise StructuredOutputFailure(
                    request.operation, "provider must return the single declared output tool"
                )
            content = json.dumps(calls[0].arguments, ensure_ascii=False)
            return content, request.output_type.model_validate(calls[0].arguments, context=self._prompts), None
        except (StructuredOutputFailure, ValidationError, AttributeError, RuntimeError) as exc:
            return "", None, str(exc)

    def _parse_typed_response(
        self,
        request: StructuredModelRequest[StructuredOutputT],
        response: Any,
        *,
        latency_ms: float,
    ) -> tuple[str, StructuredOutputT | None, str | None]:
        prompted_json = request.output_transport == "prompted_json"
        try:
            message = (
                _require_chat_choices(response)[0].message
                if prompted_json else _structured_chat_message(response)
            )
        except Exception as exc:
            return "", None, str(exc)
        if prompted_json:
            calls = getattr(message, "tool_calls", None)
            if calls is not None and (not isinstance(calls, list) or calls):
                return "", None, "prompted JSON response must not include tool calls"
            content = getattr(message, "content", None)
            if not isinstance(content, str):
                return "", None, "provider returned non-string prompted JSON content"
        else:
            content = (message.content or "").strip()
        if not content.strip():
            choice = _require_chat_choices(response)[0]
            details: list[str] = []
            finish_reason = getattr(choice, "finish_reason", None)
            if finish_reason:
                details.append(f"finish_reason={finish_reason}")
            output_tokens = ModelUsageSample.from_provider(getattr(response, "usage", None)).output_tokens
            if output_tokens is not None:
                details.append(f"output_tokens={output_tokens}")
            suffix = f" ({', '.join(details)})" if details else ""
            return "", None, "provider returned empty structured content" + suffix
        if request.output_type is BaseModel and not prompted_json:
            return content, self._default_value(request), None
        parse_result = parse_structured(
            content, request.output_type,
            operation=request.operation, version=request.version,
            model_name=getattr(response, "model", None) or self._resolved_model,
            latency_ms=latency_ms,
            allow_json_repair=not prompted_json,
            prompts=self._prompts,
        )
        if not parse_result.ok:
            return content, None, parse_result.error or "invalid structured response"
        return content, parse_result.value, None

    def _generate_chat(
        self,
        request: StructuredModelRequest[StructuredOutputT],
        invocation: ModelInvocationContinuation,
        records: list[ModelResponseRecord],
        errors: list[str],
        exchanges: list[ModelToolExchange],
        response_sink: ModelResponseSink | None,
        before_send: Callable[[], None] | None,
        dispatch_adapter: Callable[[], OpenAIModelClient] | None,
    ) -> StructuredModelResponse[StructuredOutputT]:
        chat_request = request
        for repair in range(request.max_output_repairs + 1):
            if repair < len(records):
                response = _restore_provider_response(records[repair])
            else:
                adapter = dispatch_adapter() if dispatch_adapter is not None else self
                response = adapter._receive_response(
                    request, chat_request, invocation, records, response_sink,
                    before_send,
                    structured=False,
                )
            with _decoding(response_sink, records[repair]) as outcome:
                self._check_complete_response(
                    request, response,
                    stream_protocol_failures=records[repair].stream_protocol_failures,
                )
                message = _require_chat_choices(response)[0].message
                assistant = records[repair].assistant_message
                try:
                    actions = (
                        _extract_action_invocations(message, chat_request)
                        if request.kind == "tool_calling" else ()
                    )
                    if request.kind == "tool_calling" and assistant is None:
                        raise StructuredOutputFailure(
                            request.operation, "provider returned an invalid native assistant message"
                        )
                except StructuredOutputFailure as exc:
                    outcome.status = "invalid"
                    if not (
                        repair < request.max_output_repairs
                        and request.kind == "tool_calling"
                        and request.action_choice == "required"
                        and exc.reason_code in {
                            "provider_action_missing",
                            "provider_action_arguments_invalid_json",
                        }
                    ):
                        raise
                    errors.append(exc.reason_code)
                    repair_prompt = self._prompts.get("action.repair.system")
                    repair_content = repair_prompt.render(validation_feedback=json.dumps(
                        {"reason_code": exc.reason_code,
                         **({"rejected_output": records[repair].raw_response} if dispatch_adapter is None else {})},
                        ensure_ascii=False,
                    ))
                    if assistant is None:
                        # A missing/duplicate call ID has no legal native pairing.
                        # Application owns that repair; never fabricate a call ID.
                        raise
                    exchange = ModelToolExchange(
                        assistant=assistant,
                        results=tuple(
                            ModelToolResult(call_id=call_id, content=repair_content)
                            for call_id in assistant.call_ids
                        ),
                    )
                    exchanges.append(exchange)
                    chat_request = replace(
                        request,
                        messages=[{"role": "system", "content": repair_content}, *request.messages],
                        model_history=(*request.model_history, *exchanges),
                        metadata={**request.metadata,
                                  "action_prompt_name": repair_prompt.name,
                                  "action_prompt_version": repair_prompt.version},
                    )
                    continue
            if repair != len(records) - 1:
                raise ValueError("model continuation contains responses after valid output")
            return self._response(
                request, records,
                value=None if actions else self._default_value(request),
                content=assistant.visible_text if assistant is not None else None,
                action_invocations=actions, retry_errors=errors,
                protocol_exchanges=exchanges,
            )
        raise AssertionError("chat repair loop must return or raise")


def recover_chat_model_response(
    request: StructuredModelRequest[StructuredOutputT],
    *,
    continuation: ModelInvocationContinuation,
    response_sink: ModelResponseSink | None = None,
    prompts: PromptCatalog = DEFAULT_PROMPTS,
) -> StructuredModelResponse[StructuredOutputT] | None:
    if not continuation.response_records:
        return None
    if request.kind != "tool_calling":
        raise ValueError("session model recovery requires a native action request")
    record = continuation.response_records[0]
    client = OpenAIModelClient(StructuredConfig(model=record.requested_model), replay_record=record, prompts=prompts)

    def prohibit_dispatch() -> OpenAIModelClient:
        raise _ModelDispatchRequired

    try:
        return client.generate(request, continuation=continuation, response_sink=response_sink,
                               dispatch_adapter=prohibit_dispatch)
    except _ModelDispatchRequired:
        return None


def _native_output_repair_instruction(
    output_definition: ModelActionDefinition,
    parse_error: str,
    *, prompts: PromptCatalog = DEFAULT_PROMPTS,
) -> tuple[dict[str, str], dict[str, str]]:
    prompt = prompts.get("structured.native_tool.repair.system")
    return (
        {
            "role": "system",
            "content": prompt.render(
                output_tool_name=output_definition.name,
                validation_feedback=parse_error[:2000],
            ),
        },
        {
            "structured_prompt_name": prompt.name,
            "structured_prompt_version": prompt.version,
        },
    )


def _schema_repair_instruction(
    schema: dict[str, Any],
    parse_error: str,
    *, prompts: PromptCatalog = DEFAULT_PROMPTS,
) -> tuple[dict[str, str], dict[str, str]]:
    prompt = prompts.get("structured.repair.system")
    return (
        {
            "role": "system",
            "content": prompt.render(
                validation_feedback=parse_error[:2000],
                output_schema=json.dumps(
                    schema,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
            ),
        },
        {
            "structured_prompt_name": prompt.name,
            "structured_prompt_version": prompt.version,
        },
    )


def _schema_instruction(
    schema: dict[str, Any],
    *,
    parse_error: str | None,
    prompts: PromptCatalog = DEFAULT_PROMPTS,
) -> tuple[dict[str, str], dict[str, str]]:
    if parse_error is not None:
        return _schema_repair_instruction(schema, parse_error, prompts=prompts)
    prompt = prompts.get("structured.system")
    return (
        {
            "role": "system",
            "content": prompt.render(
                output_schema=json.dumps(
                    schema, ensure_ascii=False, separators=(",", ":"),
                ),
            ),
        },
        {"structured_prompt_name": prompt.name, "structured_prompt_version": prompt.version},
    )


class StrictJsonSchemaAdapter(OpenAIModelClient):
    """Structured-output adapter for native strict JSON Schema providers."""

    def _structured_chat_request(
        self,
        request: StructuredModelRequest[StructuredOutputT],
        schema: dict[str, Any],
        *,
        parse_error: str | None,
    ) -> StructuredModelRequest[StructuredOutputT]:
        messages = request.messages
        metadata = request.metadata
        if parse_error is not None:
            instruction, prompt_metadata = _schema_repair_instruction(
                schema,
                parse_error,
                prompts=self._prompts,
            )
            messages = [instruction, *messages]
            metadata = {**metadata, **prompt_metadata}
        return replace(
            request,
            messages=messages,
            metadata=metadata,
            kind="text",
            response_format=structured_response_format(request.operation, schema),
        )


class JsonObjectStructuredAdapter(OpenAIModelClient):
    """Structured-output adapter for providers that only support JSON mode."""

    def _structured_chat_request(
        self,
        request: StructuredModelRequest[StructuredOutputT],
        schema: dict[str, Any],
        *,
        parse_error: str | None,
    ) -> StructuredModelRequest[StructuredOutputT]:
        instruction, prompt_metadata = _schema_instruction(schema, parse_error=parse_error, prompts=self._prompts)
        return replace(
            request,
            messages=[instruction, *request.messages],
            metadata={**request.metadata, **prompt_metadata},
            kind="text",
            response_format={"type": "json_object"},
        )


class RetryingStructuredModelClient:
    """Decorator for retrying transient structured model failures.

    This is the sole retry owner at the model-port boundary. The OpenAI SDK
    transport retry is disabled by ``OpenAIModelClient``; this wrapper retries
    the whole typed operation after transient transport/server failures so
    parsing, usage recording, tracing, and application code stay uniform.
    """

    def __init__(
        self,
        delegate: StructuredModelClient,
        *,
        max_retries: int,
        backoff_seconds: float = 2.0,
    ) -> None:
        self._delegate = delegate
        self._max_retries = max(0, int(max_retries))
        self._backoff_seconds = max(0.0, float(backoff_seconds))

    def measure_capacity(self, request: StructuredModelRequest[Any]) -> ModelCapacityCheck | None:
        return self._delegate.measure_capacity(request)

    def generate(
        self,
        request: StructuredModelRequest[StructuredOutputT],
        *,
        response_sink: ModelResponseSink | None = None,
        continuation: ModelInvocationContinuation | None = None,
        before_send: Callable[[], None] | None = None,
    ) -> StructuredModelResponse[StructuredOutputT]:
        current = continuation or ModelInvocationContinuation.for_request(
            request, invocation_id=uuid4().hex
        )
        current.validate_request(request)
        retry_errors: list[str] = []

        def aggregate(
            response: StructuredModelResponse[Any], technical_retries: int
        ) -> StructuredModelResponse[Any]:
            return replace(
                response,
                retry_attempts=response.retry_attempts + technical_retries,
                retry_errors=[*retry_errors, *response.retry_errors],
            )

        for attempt in range(self._max_retries + 1):
            try:
                response = self._delegate.generate(
                    request, response_sink=response_sink,
                    continuation=current.model_copy(update={"next_dispatch_is_transport_retry": True}) if attempt else current,
                    before_send=before_send,
                )
                return aggregate(response, attempt)
            except Exception as exc:
                observed = getattr(exc, "response", None)
                if observed is not None and observed.response_records:
                    current = current.model_copy(update={
                        "response_records": observed.response_records,
                    })
                if attempt >= self._max_retries or not _is_retryable_model_error(exc):
                    if observed is None and current.response_records:
                        observed = StructuredModelResponse(
                            value=None, model=current.response_records[-1].model,
                            latency_ms=0, response_records=current.response_records,
                        )
                    if observed is not None:
                        exc.response = aggregate(observed, attempt)
                    if retry_errors:
                        log_event(
                            logger, logging.WARNING, "llm.retry.exhausted",
                            prompt_name=request.operation,
                            prompt_version=request.version, attempts=attempt + 1,
                            retry_errors=retry_errors + [str(exc)[:240]],
                            provider_diagnostics=(
                                exc.diagnostics.model_dump(exclude_none=True)
                                if isinstance(exc, ModelInvocationUnavailable)
                                and exc.diagnostics else None
                            ),
                        )
                    raise
                retry_errors.append(str(exc)[:240])
                delay = self._backoff_seconds * (2**attempt)
                log_event(
                    logger, logging.WARNING, "llm.retry.scheduled",
                    prompt_name=request.operation, prompt_version=request.version,
                    attempt=attempt + 1, max_retries=self._max_retries,
                    retry_delay_seconds=round(delay, 3),
                    retry_error=retry_errors[-1],
                    provider_diagnostics=(
                        exc.diagnostics.model_dump(exclude_none=True)
                        if isinstance(exc, ModelInvocationUnavailable)
                        and exc.diagnostics else None
                    ),
                )
                if delay > 0:
                    sleep(delay)


def _is_retryable_model_error(exc: Exception) -> bool:
    if (
        isinstance(exc, (StructuredOutputFailure, ModelSelectionUnavailable, ModelInvocationDenied))
        or getattr(exc, "model_response_recording_failed", False)
        or getattr(exc, "model_before_send_failed", False)
    ):
        return False
    if isinstance(exc, ModelCapacityRefused):
        return False
    if isinstance(exc, ModelInvocationUnavailable):
        return exc.retryable
    name = exc.__class__.__name__.lower()
    message = str(exc).lower()
    retryable_names = (
        "apiconnectionerror",
        "apitimeouterror",
        "ratelimiterror",
        "internalservererror",
        "serviceunavailableerror",
        "timeout",
        "connection",
    )
    if any(token in name for token in retryable_names):
        return True
    retryable_messages = (
        "connection error",
        "connection reset",
        "connection aborted",
        "timeout",
        "timed out",
        "rate limit",
        "429",
        "500",
        "502",
        "503",
        "504",
        "temporarily unavailable",
        "service unavailable",
        "invalid provider response",
        "provider returned empty structured content",
    )
    return any(token in message for token in retryable_messages)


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
        before_send: Callable[[], None] | None = None,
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


def build_structured_model_client(
    config: StructuredConfig,
    observability: LangSmithConfig,
    *,
    provider_policy: ModelProviderPolicy | None = None,
    prompts: PromptCatalog = DEFAULT_PROMPTS,
) -> StructuredModelClient | None:
    """Select the configured provider/model structured-output capability."""
    if not (config.api_key and config.base_url and config.model):
        return None
    adapter: StructuredModelClient
    if config.output_transport == "json_object":
        adapter = JsonObjectStructuredAdapter(config, provider_policy=provider_policy, prompts=prompts)
    else:
        adapter = StrictJsonSchemaAdapter(config, provider_policy=provider_policy, prompts=prompts)
    client: StructuredModelClient = RetryingStructuredModelClient(
        adapter,
        max_retries=config.max_retries,
    )
    if observability.enabled:
        policy: TracePayloadPolicy = (
            FullTracePayloadPolicy()
            if observability.upload_inputs
            else RedactedTracePayloadPolicy()
        )
        client = ObservedStructuredModelClient(client, policy)
    from personal_agent.capabilities.model_resolution import GovernedModelClient

    return GovernedModelClient(client, provider="openai_compatible", model=config.model)


def build_chat_model_client(
    config: OpenAIConfig,
    observability: LangSmithConfig,
    *,
    model_override: str | None = None,
    provider_policy: ModelProviderPolicy | None = None,
    prompts: PromptCatalog = DEFAULT_PROMPTS,
) -> StructuredModelClient | None:
    """Composition helper for Chat Completions (``tool_calling`` / ``text``)."""
    if not (config.api_key and config.base_url):
        return None
    client: StructuredModelClient = RetryingStructuredModelClient(
        OpenAIModelClient(config, model_override=model_override, provider_policy=provider_policy, prompts=prompts),
        max_retries=config.max_retries,
    )
    if observability.enabled:
        policy: TracePayloadPolicy = (
            FullTracePayloadPolicy()
            if observability.upload_inputs
            else RedactedTracePayloadPolicy()
        )
        client = ObservedStructuredModelClient(client, policy)
    from personal_agent.capabilities.model_resolution import GovernedModelClient

    return GovernedModelClient(
        client,
        provider="openai_compatible",
        model=model_override or config.model,
    )
