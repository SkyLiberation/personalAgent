"""Chat request shaping, bounded protocol repair and decoding of recorded originals."""

from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Callable

from pydantic import BaseModel, ValidationError

from personal_agent.capabilities.contracts.model import (
    ModelActionDefinition,
    ModelActionInvocation,
    ModelAttemptRecord,
    ModelDecodeStatus,
    ModelInvocationContinuation,
    ModelInvocationUnavailable,
    ModelResponseRecord,
    ModelResponseSink,
    ModelToolExchange,
    ModelToolResult,
    ProviderFailureDiagnostics,
    StructuredModelRequest,
    StructuredModelResponse,
    StructuredOutputFailure,
    StructuredOutputT,
)
from personal_agent.capabilities.contracts.model_failure import ProviderFailure
from personal_agent.capabilities.contracts.model_usage import ModelUsageSample
from personal_agent.kernel.llm_schemas import (
    native_output_parameters,
    structured_response_format,
)
from personal_agent.kernel.logging_utils import log_event
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS
from personal_agent.kernel.structured_parse import parse_structured

from .observation import observe_attempt
from .response import (
    _extract_action_invocations,
    _require_chat_choices,
    _restore_provider_response,
    _structured_chat_message,
)

logger = logging.getLogger(__name__)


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
        observe_attempt(sink, ModelAttemptRecord(attempt_id=original.attempt_id, decode_status=outcome.status))


@dataclass(slots=True)
class _Responses:
    """One ordered set of originals, including any recovered prefix and subsequent repairs."""

    records: list[ModelResponseRecord]
    sink: ModelResponseSink | None
    send: Callable[[StructuredModelRequest[Any], int], ModelResponseRecord]
    conflicts_with_json_prompt: bool
    replayed: int = field(init=False)
    errors: list[str] = field(default_factory=list)
    exchanges: list[ModelToolExchange] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.replayed = len(self.records)

    def receive(self, request: StructuredModelRequest[Any], repair: int) -> ModelResponseRecord:
        if repair == len(self.records):
            if self.conflicts_with_json_prompt:
                raise ValueError("prompted JSON cannot use tool or response format extra_body fields")
            self.records.append(self.send(request, repair))
        return self.records[repair]

    def finish(
        self, repair: int, *, value: Any, content: str | None,
        action_invocations: tuple[ModelActionInvocation, ...] = (),
    ) -> StructuredModelResponse[Any]:
        if repair != len(self.records) - 1:
            raise ValueError("model continuation contains responses after valid output")
        return self.response(value=value, content=content, action_invocations=action_invocations)

    def response(
        self, *, value: Any = None, content: str | None = None,
        action_invocations: tuple[ModelActionInvocation, ...] = (),
    ) -> StructuredModelResponse[Any]:
        last = self.records[-1]
        if content is None:
            raw = last.raw_response
            choices = raw.get("choices") if isinstance(raw, dict) else None
            message = choices[0].get("message") if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
            body = message.get("content") if isinstance(message, dict) else None
            content = body if isinstance(body, str) else ""
        return StructuredModelResponse(
            value=value, model=last.model, latency_ms=0, content=content, response_records=tuple(self.records),
            action_invocations=action_invocations, assistant_message=last.assistant_message,
            retry_attempts=len(self.records) - 1, retry_errors=list(self.errors), protocol_exchanges=tuple(self.exchanges),
        )


@dataclass(frozen=True, slots=True)
class ChatProtocol:
    """Build and decode request-bounded exchanges. No credentials or live transport are needed for replay."""

    prompts: PromptCatalog
    provider_host: str
    model: str
    transport_id: str | None
    json_object: bool = False
    include_repair_payload: bool = False
    conflicts_with_json_prompt: bool = False

    def initial_request(self, request: StructuredModelRequest[Any]) -> StructuredModelRequest[Any]:
        if request.kind != "structured":
            return request
        schema = self.prompts.localize_schema(request.output_type.model_json_schema())
        return self._initial_structured_request(request, schema)

    def complete(
        self, request: StructuredModelRequest[StructuredOutputT], invocation: ModelInvocationContinuation,
        response_sink: ModelResponseSink | None,
        send: Callable[[StructuredModelRequest[Any], int], ModelResponseRecord],
    ) -> StructuredModelResponse[StructuredOutputT]:
        invocation.validate_request(request)
        records = list(invocation.response_records)
        for record in records:
            if (record.provider_host != self.provider_host or record.requested_model != self.model
                    or record.transport_id != self.transport_id):
                raise ValueError("model continuation provider binding mismatch")
        conflict = request.output_transport == "prompted_json" and (
            self.conflicts_with_json_prompt
            or bool({"tools", "tool_choice", "response_format"}.intersection(request.extra_body or {}))
        )
        log = _Responses(records, response_sink, send, conflict)
        try:
            if request.kind == "structured":
                return self._generate_structured(request, log)
            return self._generate_chat(request, log)
        except Exception as exc:
            if log.records:
                exc.response = log.response()
            raise

    @staticmethod
    def _default_value(request: StructuredModelRequest[Any]) -> Any:
        try:
            return request.output_type()  # type: ignore[call-arg]
        except Exception:
            return None

    def _check_complete_response(
        self, request: StructuredModelRequest[Any], response: Any,
        original: ModelResponseRecord,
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
                request.operation, ProviderFailure(reason="content_rejected", attempt_id=original.attempt_id),
                model=self.model, provider_host=self.provider_host,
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
        if original.stream_protocol_failures:
            first = original.stream_protocol_failures[0]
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
            description=self.prompts.get("structured.native_output.description").template,
            input_schema=self.prompts.localize_schema(native_output_parameters(request.output_type)), strict=False,
        )
        return replace(request, kind="tool_calling", output_transport=None,
                       action_choice="required", action_definitions=(output,))

    def _initial_structured_request(
        self, request: StructuredModelRequest[StructuredOutputT], schema: dict[str, Any],
    ) -> StructuredModelRequest[StructuredOutputT]:
        if request.output_transport == "native_tool":
            return self._native_output_request(request)
        if request.output_transport == "prompted_json":
            instruction, prompt_metadata = _schema_instruction(schema, parse_error=None, prompts=self.prompts)
            return replace(
                request, kind="text", output_transport=None, response_format=None,
                messages=[instruction, *request.messages],
                metadata={**request.metadata, **prompt_metadata},
            )
        if self.json_object:
            instruction, metadata = _schema_instruction(schema, parse_error=None, prompts=self.prompts)
            return replace(
                request, messages=[instruction, *request.messages], metadata={**request.metadata, **metadata},
                kind="text", response_format={"type": "json_object"},
            )
        return replace(request, kind="text", response_format=structured_response_format(request.operation, schema))

    def _generate_structured(
        self, request: StructuredModelRequest[StructuredOutputT], log: _Responses,
    ) -> StructuredModelResponse[StructuredOutputT]:
        schema = self.prompts.localize_schema(request.output_type.model_json_schema())
        native = request.output_transport == "native_tool"
        chat_request = self._initial_structured_request(request, schema)
        output_definition = chat_request.action_definitions[0] if native else None
        for repair in range(request.max_output_repairs + 1):
            record = log.receive(chat_request, repair)
            response = _restore_provider_response(record)
            with _decoding(log.sink, record) as outcome:
                try:
                    self._check_complete_response(
                        request, response, record,
                    )
                    if native:
                        content, parsed, parse_error = self._parse_native_output(
                            request, response
                        )
                    else:
                        content, parsed, parse_error = self._parse_typed_response(
                            request, response, latency_ms=record.latency_ms
                        )
                except StructuredOutputFailure as exc:
                    if not native:
                        raise
                    content, parsed, parse_error = "", None, str(exc)
                if parse_error is not None:
                    outcome.status = "invalid"
            if parse_error is None:
                return log.finish(repair, value=parsed, content=content)
            if repair == request.max_output_repairs:
                raise StructuredOutputFailure(request.operation, parse_error)
            log.errors.append(parse_error)
            chat_request, exchange = self._structured_repair_request(
                chat_request, schema, parse_error, record,
                output_definition=output_definition,
            )
            if exchange is not None:
                log.exchanges.append(exchange)
            if repair >= log.replayed:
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
                output_definition, parse_error, prompts=self.prompts
            )
        else:
            instruction, prompt_metadata = _schema_repair_instruction(schema, parse_error, prompts=self.prompts)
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
                    "content": self.prompts.render(
                        "structured.repair.raw_output",
                        raw_output=json.dumps(record.raw_response, ensure_ascii=False, separators=(",", ":")),
                    ),
                })
            messages.append(instruction)
        return replace(
            request, messages=messages, model_history=history,
            metadata={**request.metadata, **prompt_metadata},
        ), exchange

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
            return content, request.output_type.model_validate(calls[0].arguments, context=self.prompts), None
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
            model_name=getattr(response, "model", None) or self.model,
            latency_ms=latency_ms,
            allow_json_repair=not prompted_json,
            prompts=self.prompts,
        )
        if not parse_result.ok:
            return content, None, parse_result.error or "invalid structured response"
        return content, parse_result.value, None

    def _generate_chat(
        self, request: StructuredModelRequest[StructuredOutputT], log: _Responses,
    ) -> StructuredModelResponse[StructuredOutputT]:
        chat_request = request
        for repair in range(request.max_output_repairs + 1):
            record = log.receive(chat_request, repair)
            response = _restore_provider_response(record)
            with _decoding(log.sink, record) as outcome:
                self._check_complete_response(
                    request, response, record,
                )
                message = _require_chat_choices(response)[0].message
                assistant = record.assistant_message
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
                    log.errors.append(exc.reason_code)
                    repair_prompt = self.prompts.get("action.repair.system")
                    repair_content = repair_prompt.render(validation_feedback=json.dumps(
                        {"reason_code": exc.reason_code,
                         **({"rejected_output": record.raw_response} if self.include_repair_payload else {})},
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
                    log.exchanges.append(exchange)
                    chat_request = replace(
                        request,
                        messages=[{"role": "system", "content": repair_content}, *request.messages],
                        model_history=(*request.model_history, *log.exchanges),
                        metadata={**request.metadata,
                                  "action_prompt_name": repair_prompt.name,
                                  "action_prompt_version": repair_prompt.version},
                    )
                    continue
            return log.finish(
                repair,
                value=None if actions else self._default_value(request),
                content=assistant.visible_text if assistant is not None else None,
                action_invocations=actions,
            )
        raise AssertionError("chat repair loop must return or raise")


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
