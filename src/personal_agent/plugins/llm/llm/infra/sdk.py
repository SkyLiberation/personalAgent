"""OpenAI-compatible SDK transport, streaming and attempt accounting."""

from __future__ import annotations

import json
import logging
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any, Callable, Iterable

import httpx
from openai import APIError, OpenAI
from openai.lib.streaming.chat import ChatCompletionStreamState
from openai.types.chat import ChatCompletionChunk
from pydantic import BaseModel

from personal_agent.capabilities.contracts.model import (
    ModelAttemptRecord,
    ModelCapacityCheck,
    ModelCapacityRefused,
    ModelDelta,
    ModelHistoryRefused,
    ModelInvocationRecorder,
    ModelInvocationUnavailable,
    ModelResponseRecord,
    ModelRuntimeFeedback,
    ModelStreamProtocolFailure,
    ModelUserHistoryMessage,
    ProviderFailureDiagnostics,
    StreamUsage,
    StructuredModelRequest,
)
from personal_agent.capabilities.contracts.model_failure import ProviderFailure
from personal_agent.capabilities.model_resolution import model_call_intent
from personal_agent.infra.model_providers import AdapterBinding, ModelSend
from personal_agent.infra.model_providers.failure import (
    classify_provider_failure,
    provider_error_detail,
)
from personal_agent.kernel.logging_utils import log_event

from .capacity import check_model_capacity
from .history_wire import (
    encode_runtime_feedback,
    encode_tool_exchange,
)
from .http_transport import (
    ModelTransportAttempt,
    canonical_wire_request_json,
    clean_provider_diagnostic,
    model_http_client,
    model_transport_snapshot,
    provider_exception_chain,
)
from .observation import observe_attempt, record_fact
from .timeout import ModelWaitExpired, ModelWatchdog

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _ProviderCompletion:
    payload: Any
    stream_protocol_failures: tuple[ModelStreamProtocolFailure, ...] = ()


def _deltas(chunk: ChatCompletionChunk, attempt_id: str, ordinal: int) -> Iterable[ModelDelta]:
    for choice in chunk.choices:
        delta = choice.delta
        if delta.content:
            yield ModelDelta(attempt_id, ordinal, choice.index, "text", delta.content)
        reasoning = getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None)
        if isinstance(reasoning, str) and reasoning:
            yield ModelDelta(attempt_id, ordinal, choice.index, "reasoning", reasoning)
        for call in delta.tool_calls or ():
            function = call.function
            if call.id or (function and (function.name or function.arguments)):
                yield ModelDelta(attempt_id, ordinal, choice.index, "tool_call",
                                 (function.arguments or "") if function else "", call.index, call.id,
                                 function.name if function else None)
        if function := delta.function_call:
            yield ModelDelta(attempt_id, ordinal, choice.index, "tool_call", function.arguments or "",
                             tool_index=0, tool_name=function.name)


def _aggregate_chat_chunks(
    chunks: Iterable[ChatCompletionChunk], attempt: ModelTransportAttempt,
    watchdog: ModelWatchdog, emit: Callable[[ModelDelta | StreamUsage], None] | None,
) -> _ProviderCompletion:
    """Keep role structural on SDK consumption copies and retain sticky errors."""
    state = ChatCompletionStreamState(response_format={"type": "text"}, input_tools=[])
    first_roles: dict[int, str] = {}
    seen_choices: set[int] = set()
    failures: dict[int, ModelStreamProtocolFailure] = {}
    legal_roles = frozenset({"developer", "system", "user", "assistant", "tool"})
    for ordinal, chunk in enumerate(chunks, start=1):
        if chunk.object != "chat.completion.chunk":
            continue
        deltas = tuple(_deltas(chunk, attempt.attempt_id, ordinal))
        meaningful = any(delta.meaningful for delta in deltas)
        terminal = any(choice.finish_reason for choice in chunk.choices)
        progress = meaningful or terminal or chunk.usage is not None
        with watchdog.consuming() if progress else nullcontext():
            if meaningful:
                attempt.observe_delta()
            if terminal:
                attempt.terminal_frame_ms = attempt.elapsed_ms()
            if emit is not None:
                for delta in deltas:
                    emit(delta)
                if (usage := chunk.usage) is not None:
                    emit(StreamUsage(attempt.attempt_id, usage.prompt_tokens, usage.completion_tokens, usage.total_tokens))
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


def _close_provider_client(client: OpenAI) -> None:
    close = getattr(client, "close", None)
    if not callable(close):
        return
    try:
        close()
    except Exception:
        logger.debug("failed to close model provider client", exc_info=True)


class OpenAIModelClient:
    """Encode and send one OpenAI-compatible request, recording the original before decoding."""

    def __init__(self, binding: AdapterBinding) -> None:
        self._config = binding.config
        self._prompts = binding.prompts
        self._route = binding.route
        self._authorize_dispatch = binding.authorize
        self._trust_environment = binding.trust_environment
        self._provider_policy = binding.policy
        self._provider_failure_rule = binding.adapter.failure
        self._resolved_model = binding.config.model
        self._provider_host = binding.provider_host
        self._transport_id = binding.transport_id

    def _client(self, attempt: ModelTransportAttempt, timeout: float) -> OpenAI:
        return OpenAI(
            api_key=self._config.api_key,
            base_url=self._config.base_url,
            timeout=timeout,
            max_retries=0,
            http_client=model_http_client(
                api_key=self._config.api_key, timeout=timeout,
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
        if request.kind == "tool_calling" and request.action_definitions:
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
        if self._route is not None and capacity is not None and limit is not None:
            return min(limit, capacity.max_output_tokens)
        return limit

    def measure_capacity(self, request: StructuredModelRequest[Any], *, stream: bool) -> ModelCapacityCheck | None:
        if self._config.capacity is None:
            return None
        return check_model_capacity(
            operation=request.operation, provider_host=self._provider_host, model=self._resolved_model,
            kwargs=self._chat_kwargs(request, stream=stream), capacity=self._config.capacity,
        )

    def _provider_unavailable(
        self,
        operation: str,
        exc: Exception,
        attempt_id: str,
    ) -> ModelInvocationUnavailable:
        return ModelInvocationUnavailable(
            operation,
            classify_provider_failure(exc, attempt_id=attempt_id, provider_rule=self._provider_failure_rule),
            model=self._resolved_model,
            provider_host=self._provider_host,
            diagnostics=self._provider_diagnostics(exc),
        )

    def _provider_diagnostics(
        self, exc: Exception
    ) -> ProviderFailureDiagnostics | None:
        envelope, detail = provider_error_detail(exc)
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

    def _sdk_completion(
        self, client: OpenAI, operation: str, kwargs: dict[str, Any], attempt: ModelTransportAttempt,
        watchdog: ModelWatchdog, emit: Callable[[ModelDelta | StreamUsage], None] | None,
    ) -> _ProviderCompletion:
        try:
            if kwargs.get("stream"):
                with client.chat.completions.create(**kwargs) as stream:
                    return _aggregate_chat_chunks(stream, attempt, watchdog, emit)
            return _ProviderCompletion(payload=client.chat.completions.create(**kwargs))
        except (APIError, httpx.TransportError) as exc:
            raise self._provider_unavailable(operation, exc, attempt.attempt_id) from exc

    def send(self, attempt: ModelSend) -> ModelResponseRecord:
        kwargs = self._chat_kwargs(attempt.chat_request, stream=attempt.stream)
        return self._receive_response(attempt, kwargs)

    def _receive_response(self, send: ModelSend, kwargs: dict[str, Any]) -> ModelResponseRecord:
        request, invocation, response_sink = send.request, send.invocation, send.response_sink
        capacity = self._check_send_capacity(request.operation, kwargs)
        if send.before_send is not None:
            try:
                send.before_send(capacity)
            except Exception as exc:
                exc.model_before_send_failed = True
                raise
        if self._authorize_dispatch is not None:
            intent = model_call_intent(request, invocation.invocation_id).model_copy(
                update={"max_output_tokens": self._request_output_limit(request)}
            )
            self._authorize_dispatch(intent)
        attempt = ModelTransportAttempt()
        wire = canonical_wire_request_json(kwargs)
        request_sha256 = sha256(wire.encode("utf-8")).hexdigest()
        if isinstance(response_sink, ModelInvocationRecorder) and response_sink.archive_wire is not None:
            archive_wire = response_sink.archive_wire
            record_fact(lambda raw: archive_wire(attempt.attempt_id, raw), wire)
        streaming = bool(kwargs.get("stream"))
        timeout = self._config.stream_idle_timeout_seconds if streaming else self._config.timeout_seconds

        def observe(**facts: Any) -> None:
            observe_attempt(response_sink, ModelAttemptRecord(
                attempt_id=attempt.attempt_id, route=self._route, **facts,
            ))

        observe(capacity=capacity, protocol_repair_no=send.protocol_repair_no,
                retry_of_attempt_id=send.retry_of_attempt_id, wire_request_sha256=request_sha256)
        client = self._client(attempt, timeout)
        try:
            if invocation.deadline_at is not None and datetime.now(UTC) >= invocation.deadline_at:
                raise ModelInvocationUnavailable(request.operation, ProviderFailure(reason="timeout"),
                                                 stop_reason="deadline_exceeded")
            attempt.enter()
            observe(dispatched=True, dispatched_at=attempt.dispatched_at, protocol_repair_no=send.protocol_repair_no,
                    retry_of_attempt_id=send.retry_of_attempt_id)
            watchdog = ModelWatchdog(started=attempt.started, seconds=timeout, streaming=streaming,
                                     deadline_at=invocation.deadline_at)
            try:
                completion = watchdog.run(
                    lambda: self._sdk_completion(client, request.operation, kwargs, attempt, watchdog, send.emit),
                    request.operation,
                )
            except ModelWaitExpired as expired:
                failure = ProviderFailure(reason="timeout", attempt_id=attempt.attempt_id)
                observe(dispatched=True, caller_timed_out=True, caller_timeout_kind=expired.kind, failure=failure,
                        caller_deadline_ms=expired.deadline_ms,
                        first_byte_ms=attempt.first_byte_ms, first_delta_ms=attempt.first_delta_ms,
                        last_delta_ms=attempt.last_delta_ms, terminal_frame_ms=attempt.terminal_frame_ms,
                        elapsed_ms=attempt.elapsed_ms())
                raise ModelInvocationUnavailable(request.operation, failure) from expired
            except Exception as exc:
                observe(dispatched=True, failure=exc.failure if isinstance(exc, ModelInvocationUnavailable) else None,
                        elapsed_ms=attempt.elapsed_ms(), first_byte_ms=attempt.first_byte_ms,
                        first_delta_ms=attempt.first_delta_ms, last_delta_ms=attempt.last_delta_ms,
                        terminal_frame_ms=attempt.terminal_frame_ms)
                raise
            elapsed = attempt.elapsed_ms()
        finally:
            _close_provider_client(client)

        # Only a complete, in-time SDK result can reach the original store.
        try:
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
                record_fact(response_sink.archive, record)
        except Exception:
            observe(original_write_failed=True)
            raise
        if response_sink is not None:
            record_fact(response_sink, record)
        return record
