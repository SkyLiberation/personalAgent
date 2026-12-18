"""Provider-neutral model invocation protocol contracts."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Annotated, Any, Callable, Generic, Literal, Protocol, TypedDict, TypeVar
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_serializer, model_validator
from personal_agent.capabilities.contracts.model_failure import ModelRetryPlan, ModelRetryPolicy, ModelRetryStop, ModelTimeoutKind, ProviderFailure

from personal_agent.capabilities.contracts.model_usage import ModelUsageSample, summarize_model_usage
from personal_agent.kernel.config_models import ModelCapacityConfig
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.kernel.contracts.tool import ToolBindingIdentity
from personal_agent.kernel.timing import ProcessInstant

StructuredOutputT = TypeVar("StructuredOutputT", bound=BaseModel)
ModelRequestKind = Literal[
    "structured",
    "tool_calling",
    "text",
]
ModelReasoningEffort = Literal["minimal", "low", "medium", "high", "xhigh"]
ModelOutputTransport = Literal["native_tool", "prompted_json"]
ModelActionKind = Literal["tool", "agent", "answer_result"]
MODEL_ACTION_NAME_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"
ModelRouteId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
ModelSelectionRefusal = Literal[
    "model_route_missing", "model_route_denied", "model_not_published",
    "model_effort_unsupported", "model_credentials_missing", "model_route_changed",
    "prepared_model_call_consumed",
]
PROVIDER_DIAGNOSTIC_MAX_CHARS = 512
StructuredOutputFailureCode = Literal[
    "structured_output_invalid",
    "provider_action_missing",
    "provider_action_type_unsupported",
    "provider_action_call_id_missing",
    "provider_action_call_id_invalid",
    "provider_action_call_id_duplicate",
    "provider_action_unknown",
    "provider_action_arguments_invalid_json",
    "provider_action_arguments_not_object",
    "provider_action_plan_payload_invalid",
    "provider_action_todo_payload_invalid",
    "provider_action_tool_payload_invalid",
    "provider_action_agent_payload_invalid",
    "provider_action_answer_result_payload_invalid",
    "provider_action_clarification_payload_invalid",
    "provider_action_restriction_payload_invalid",
    "provider_action_multiple_controls",
    "provider_action_exclusive",
    "provider_action_definition_invalid",
]

ToolBranchKey = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*\.v[1-9][0-9]*$")]
ToolStepHandlerKey = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*\.v[1-9][0-9]*$")]
ToolPathRoot = Annotated[str, Field(pattern=r"^/?(?:[a-z][a-z0-9_-]*/)+$")]


class ModelSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    route_id: ModelRouteId
    model_id: str = Field(min_length=1, max_length=256)
    explicit_effort: str | None = Field(default=None, min_length=1, max_length=32)


class ModelRouteOption(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    route_id: ModelRouteId
    model_id: str
    label: str
    efforts: tuple[str, ...] = ()


class ModelDispatchRoute(ModelSelection):
    """Non-secret settings observed for a single prepared physical request."""

    effective_effort: str | None = None
    effort_source: Literal["explicit", "deployment_default", "provider_default"]
    version: str = Field(min_length=1)
    transport_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    transport_retry_limit: int = Field(ge=0)


class ModelSelectionUnavailable(ValueError):
    def __init__(self, selection: ModelSelection, reason_code: ModelSelectionRefusal) -> None:
        self.selection = selection
        self.reason_code = reason_code
        super().__init__(f"会话模型 {selection.route_id}/{selection.model_id} 不可用（{reason_code}）")


class ModelToolBranch(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    key: ToolBranchKey
    target_name: str
    binding: ToolBindingIdentity
    concurrency: Literal["parallel", "exclusive"]
    deduplicate: bool = False
    read_only: bool = False
    safely_retryable: bool = False
    planning_safe: bool = False
    path_roots: tuple[ToolPathRoot, ...] = ()
    handler_key: ToolStepHandlerKey | None = None


class ModelControlBinding(BaseModel):
    """Versioned identity of a trusted, Conversation-local tool."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    handler_key: ToolStepHandlerKey
    exclusive_submission: bool = False
    payload_failure: StructuredOutputFailureCode


class ModelActionDefinition(BaseModel):
    """One provider-neutral action exposed to a model for this invocation.

    ``name`` is the provider-safe wire identity. ``target_name`` remains the
    canonical Application capability or control identity and is never accepted
    from the model. The Adapter consumes the definition to build provider tool
    declarations; the Application consumes the same immutable definition to
    decode the selected wire name without maintaining a second registry.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(pattern=MODEL_ACTION_NAME_PATTERN)
    kind: ModelActionKind
    target_name: str = Field(min_length=1)
    description: str = ""
    input_schema: dict[str, Any]
    strict: bool = True
    model_integer_string_fields: tuple[str, ...] = ()
    tool_branches: tuple[ModelToolBranch, ...] = ()
    control: ModelControlBinding | None = None

    @model_serializer(mode="wrap")
    def _serialize_reading_contract(self, handler):
        serialized = handler(self)
        if not self.model_integer_string_fields:
            # Preserve the sealed identity of declarations with the original read contract.
            serialized.pop("model_integer_string_fields", None)
        if not self.tool_branches:
            serialized.pop("tool_branches", None)
        if self.control is None:
            serialized.pop("control", None)
        return serialized

    @model_validator(mode="after")
    def _requires_object_input(self) -> "ModelActionDefinition":
        if self.input_schema.get("type") != "object":
            raise ValueError("model action input_schema must have an object root")
        if len({branch.key for branch in self.tool_branches}) != len(self.tool_branches):
            raise ValueError("tool branch keys must be unique within the model action")
        if self.control is not None and (self.kind != "tool" or self.tool_branches):
            raise ValueError("local control cannot declare a business dispatch branch")
        if self.model_integer_string_fields and self.kind != "tool":
            raise ValueError("only business tools can declare integer string fields")
        return self


class ModelActionInvocation(BaseModel):
    """A structurally validated provider action call at the model Port boundary."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    call_id: str = Field(min_length=1, pattern=r"^[^\x00]+$")
    name: str = Field(pattern=MODEL_ACTION_NAME_PATTERN)
    arguments: dict[str, Any]


class ModelAssistantMessage(BaseModel):
    """Provider-owned assistant JSON, bound to the provider that can consume it."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    provider_host: str = Field(min_length=1)
    model: str = Field(min_length=1)
    payload: dict[str, Any]
    transport_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_serializer(mode="wrap")
    def _serialize_transport_identity(self, handler):
        value = handler(self)
        if self.transport_id is None:
            value.pop("transport_id", None)
        return value

    @model_validator(mode="after")
    def _valid_pairing_identity(self):
        if self.payload.get("role") != "assistant":
            raise ValueError("native history requires the original assistant role")
        calls = self.payload.get("tool_calls")
        if calls is None:
            calls = []
        if not isinstance(calls, list) or any(
            not isinstance(call, dict) or not isinstance(call.get("id"), str)
            or not call["id"] for call in calls
        ):
            raise ValueError("native history requires actual nonempty tool call IDs")
        if len(set(self.call_ids)) != len(self.call_ids):
            raise ValueError("native history tool call IDs must be unique")
        return self

    @property
    def call_ids(self) -> tuple[str, ...]:
        return tuple(call["id"] for call in self.payload.get("tool_calls") or [])

    @property
    def visible_text(self) -> str | None:
        """The provider's exact visible text, independent of reasoning fields."""
        content = self.payload.get("content")
        return content if isinstance(content, str) else None


class ModelToolResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    call_id: str = Field(min_length=1)
    content: str


class ModelToolExchange(BaseModel):
    """A complete protocol exchange; tool content is a projection, not authority."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    assistant: ModelAssistantMessage
    results: tuple[ModelToolResult, ...] = ()
    runtime_feedback: tuple[str, ...] = ()
    context_before: tuple[str, ...] = ()
    before_message_index: int | None = Field(default=None, ge=0)

    @model_serializer(mode="wrap")
    def serialize_position(self, handler):
        value = handler(self)
        if self.before_message_index is None:
            value.pop("before_message_index", None)
        if not self.runtime_feedback:
            value.pop("runtime_feedback", None)
        if not self.context_before:
            value.pop("context_before", None)
        return value

    @model_validator(mode="after")
    def _complete_pairing(self):
        if tuple(result.call_id for result in self.results) != self.assistant.call_ids:
            raise ValueError("native exchange must pair every call in original order")
        return self


class ModelRejectedToolCall(BaseModel):
    """Public, possibly incomplete fields of a rejected call, presented as data."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str | None = None
    name: str | None = None
    arguments: str | None = None


class ModelRejectedOutput(BaseModel):
    """Response provenance and an allowlisted excerpt for explaining a rejection."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    invocation_id: str = Field(min_length=1)
    attempt_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    content: str | None = None
    tool_calls: tuple[ModelRejectedToolCall, ...] = ()

    def public_json(self) -> str:
        if not self.content and not self.tool_calls:
            return ""
        return self.model_dump_json(include={"content", "tool_calls"}, exclude_none=True, exclude_defaults=True)


class ModelRuntimeFeedback(BaseModel):
    """A positioned Runtime message without a provider tool exchange."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    feedback: str = Field(min_length=1)
    context_before: tuple[str, ...] = ()
    before_message_index: int | None = Field(default=None, ge=0)
    rejected_output: ModelRejectedOutput | None = None

    @model_serializer(mode="wrap")
    def serialize_rejection(self, handler):
        value = handler(self)
        if self.rejected_output is None:
            value.pop("rejected_output", None)
        return value


class ModelUserHistoryMessage(BaseModel):
    """A user message positioned among completed native exchanges."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    user_text: str = Field(min_length=1)
    context_before: tuple[str, ...] = ()
    before_message_index: int | None = Field(default=None, ge=0)


ModelHistoryEntry = ModelToolExchange | ModelRuntimeFeedback | ModelUserHistoryMessage


class ProviderExceptionFrame(BaseModel):
    """One bounded cause/context frame; messages exclude HTTP error bodies."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_max_length=PROVIDER_DIAGNOSTIC_MAX_CHARS)

    relation: Literal["root", "cause", "context"]
    exception_type: str
    message: str | None = None


class ModelTransportDiagnostics(BaseModel):
    """Request-local HTTP observations, independent of model usage or success."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_max_length=PROVIDER_DIAGNOSTIC_MAX_CHARS)

    attempt_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    provider_host: str
    phase: str | None = None
    failure_phase: str | None = None
    status_code: int | None = None
    headers_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    first_byte_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    last_byte_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    elapsed_seconds: float = Field(ge=0, allow_inf_nan=False)
    body_bytes: int = Field(default=0, ge=0)
    body_chunks: int = Field(default=0, ge=0)
    body_complete: bool = False
    closed: bool = False
    content_type: str | None = None
    content_length: str | None = None
    transfer_encoding: str | None = None
    content_encoding: str | None = None
    provider_request_id: str | None = None
    retry_after: str | None = None
    connect_host: str | None = None
    connect_port: int | None = Field(default=None, ge=0, le=65535)
    peer_host: str | None = None
    peer_port: int | None = Field(default=None, ge=0, le=65535)


class ProviderFailureDiagnostics(BaseModel):
    """Bounded, redacted provider facts for internal failure observability."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        str_max_length=PROVIDER_DIAGNOSTIC_MAX_CHARS,
    )

    error_code: str | None = None
    error_type: str | None = None
    message: str | None = None
    request_id: str | None = None
    retry_after: str | None = None
    exception_chain: tuple[ProviderExceptionFrame, ...] = Field(default=(), max_length=8)
    transport: ModelTransportDiagnostics | None = None


class ModelInvocationUnavailable(RuntimeError):
    """A model call could not produce a usable provider response.

    This is a framework-boundary error: infra adapters may attach diagnostic
    facts, while application code should expose only a stable user-facing
    failure. ``provider_host`` is intentionally host-only so credentials and
    raw provider payloads cannot cross the boundary.
    """

    def __init__(
        self,
        operation: str,
        failure: ProviderFailure,
        *,
        model: str | None = None,
        provider_host: str | None = None,
        diagnostics: ProviderFailureDiagnostics | None = None,
        provider_response_complete: bool = False,
        stop_reason: ModelRetryStop = "terminal_failure",
    ) -> None:
        self.operation = operation
        self.failure = failure
        self.model = model
        self.provider_host = provider_host
        self.stop_reason = stop_reason
        self.diagnostics = diagnostics
        # A complete rejected ChatCompletion can carry actual usage. This does
        # not assert usage fields are present, nor that the request succeeded.
        self.provider_response_complete = provider_response_complete
        # Completed responses before a later transport failure remain billable.
        self.response: "StructuredModelResponse[Any] | None" = None
        self.prior_responses: tuple[StructuredModelResponse[Any], ...] = ()
        super().__init__(f"{operation} model provider unavailable ({failure.reason})")

    @property
    def status_code(self) -> int | None:
        return self.failure.status_code

    @property
    def attempt_id(self) -> str | None:
        return self.failure.attempt_id


class StructuredOutputFailure(ValueError):
    """The provider returned content that failed the typed output contract."""

    def __init__(
        self,
        operation: str,
        reason: str,
        *,
        reason_code: StructuredOutputFailureCode = "structured_output_invalid",
        action_name: str | None = None,
        action_kind: ModelActionKind | None = None,
        field_paths: tuple[str, ...] = (),
        error_types: tuple[str, ...] = (),
        repair_hints: tuple[str, ...] = (),
    ) -> None:
        if len(field_paths) != len(error_types):
            raise ValueError("structured output diagnostic fields must align")
        self.operation = operation
        self.reason = reason
        self.reason_code = reason_code
        self.action_name = action_name
        self.action_kind = action_kind
        self.field_paths = field_paths
        self.error_types = error_types
        self.repair_hints = repair_hints
        # A rejected provider response remains an observed, billable call.
        # Only the adapter attaches this; it contains no admitted actions.
        self.response: "StructuredModelResponse[Any] | None" = None
        self.prior_responses: tuple[StructuredModelResponse[Any], ...] = ()
        super().__init__(f"{operation} structured parse failed: {reason}")


class ModelCapacityCheck(BaseModel):
    """Estimated final wire-body capacity, without changing its content."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    operation: str
    provider_host: str
    model: str
    payload_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    estimator_version: Literal["ascii_json_bytes_v1", "utf8_json_density_v1"] = "ascii_json_bytes_v1"
    envelope_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    measurement_kind: Literal["estimated"] = "estimated"
    serialized_body_bytes: int = Field(ge=0)
    estimated_input_tokens: int = Field(ge=0)
    requested_output_tokens: int | None
    output_reserve_tokens: int = Field(gt=0)
    protocol_reserve_tokens: int = Field(ge=0)
    context_window_tokens: int = Field(gt=0)


class ModelCapacityRefused(ValueError):
    """A local deterministic refusal; completed earlier responses stay billable."""

    def __init__(
        self,
        operation: str,
        reason_code: Literal[
            "context_capacity_exceeded",
            "output_capacity_exceeded",
            "capacity_profile_mismatch",
            "capacity_payload_unsupported",
            "history_exchange_unsupported",
        ],
        *,
        check: ModelCapacityCheck | None = None,
    ) -> None:
        self.operation = operation
        self.reason_code = reason_code
        self.check = check
        self.response: StructuredModelResponse[Any] | None = None
        self.prior_responses: tuple[StructuredModelResponse[Any], ...] = ()
        super().__init__(f"{operation} model capacity refused ({reason_code})")


class ModelHistoryRefused(ModelCapacityRefused):
    """The target cannot safely represent a history exchange before it sends."""

    def __init__(self, operation: str, detail: str, *, before_message_index: int | None = None) -> None:
        super().__init__(operation, "history_exchange_unsupported")
        self.detail = detail
        self.before_message_index = before_message_index
        position = "末尾" if before_message_index is None else f"消息 {before_message_index + 1} 前"
        self.args = (f"{operation} 无法续接{position}的模型历史。{detail}",)


AttemptMilliseconds = Annotated[float, Field(ge=0, allow_inf_nan=False)]
ModelDecodeStatus = Literal["pending", "decoded", "invalid", "error"]


class ModelAttemptRecord(BaseModel):
    """One physical dispatch. A caller timeout closes the attempt to further results."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    attempt_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    dispatched: bool = False
    dispatched_at: ProcessInstant | None = None
    route: ModelDispatchRoute | None = None
    wire_request_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$",
                                           description="SHA-256 of the canonical outbound JSON body")
    protocol_repair_no: int | None = Field(default=None, ge=0)
    retry_of_attempt_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    caller_timeout_kind: ModelTimeoutKind | None = None
    caller_timed_out: bool = False
    caller_deadline_ms: AttemptMilliseconds | None = None
    failure: ProviderFailure | None = None
    original_write_failed: bool = False
    decode_status: ModelDecodeStatus | None = None
    capacity: ModelCapacityCheck | None = None
    first_byte_ms: AttemptMilliseconds | None = None
    first_delta_ms: AttemptMilliseconds | None = None
    last_delta_ms: AttemptMilliseconds | None = None
    terminal_frame_ms: AttemptMilliseconds | None = None
    elapsed_ms: AttemptMilliseconds | None = None

    @property
    def transport_retry(self) -> bool:
        return self.retry_of_attempt_id is not None

    @model_validator(mode="after")
    def _validate_attempt_evidence(self):
        if self.caller_timed_out != (self.caller_timeout_kind is not None):
            raise ValueError("a caller timeout requires its cause")
        if self.caller_timed_out and (self.caller_deadline_ms is None or self.failure is None
                                      or self.failure.reason != "timeout"):
            raise ValueError("a caller timeout requires the elapsed deadline and timeout failure")
        if self.retry_of_attempt_id == self.attempt_id:
            raise ValueError("a transport retry cannot continue itself")
        if self.failure is not None:
            if self.failure.attempt_id != self.attempt_id or not self.dispatched:
                raise ValueError("provider failure must refer to this dispatched attempt")
            if self.failure.reason not in {"content_rejected", "unknown_result"} and self.decode_status is not None:
                raise ValueError("a failed transport cannot also have a complete response")
        return self

    def observe(self, observation: "ModelAttemptRecord") -> "ModelAttemptRecord":
        """Combine independent positive observations without replacing a settled fact."""
        if observation.attempt_id != self.attempt_id:
            raise ValueError("model attempt identity mismatch")
        # Only top-level None means unobserved. Nested contracts can require explicit nulls.
        update = {name: value for name, value in observation.model_dump().items() if value is not None}
        for name, value in update.items():
            previous = getattr(self, name)
            if name in ("dispatched", "caller_timed_out", "original_write_failed"):
                update[name] = previous or value
            elif name == "decode_status" and (previous == "pending" or value == "pending"):
                update[name] = value if previous in (None, "pending") else previous
            elif name == "failure" and previous is not None and (
                previous.reason == "unknown_result" or observation.failure.reason == "unknown_result"
            ):
                update[name] = value if observation.failure.reason != "unknown_result" else previous
            elif previous is not None and getattr(observation, name) != previous:
                raise ValueError(f"model attempt {name} settlement conflict")
        return ModelAttemptRecord.model_validate({**self.model_dump(), **update})


@dataclass(frozen=True, slots=True)
class StructuredModelRequest(Generic[StructuredOutputT]):
    operation: str
    version: str
    messages: list[dict[str, Any]]
    output_type: type[StructuredOutputT]
    context_projection_ref: str
    consumer_key: str | None = None
    sensitivity: Literal["public", "internal", "confidential", "restricted"] = (
        "internal"
    )
    temperature: float = 0
    # None delegates the output limit to the provider's model default.
    max_tokens: int | None = None
    reasoning_effort: ModelReasoningEffort | None = None
    kind: ModelRequestKind = "structured"
    action_definitions: tuple[ModelActionDefinition, ...] = ()
    action_choice: Literal["none", "auto", "required"] | None = None
    response_format: dict[str, object] | None = None
    output_transport: ModelOutputTransport | None = None
    extra_body: dict[str, object] | None = None
    metadata: dict[str, object] = field(default_factory=dict)
    max_output_repairs: int = 1
    model_history: tuple[ModelHistoryEntry, ...] = ()

    def __post_init__(self) -> None:
        positions = [len(self.messages) if item.before_message_index is None else item.before_message_index
                     for item in self.model_history]
        if any(position > len(self.messages) for position in positions) or positions != sorted(positions):
            raise ValueError("native history positions must be ordered within the request messages")
        if self.consumer_key is not None and (not isinstance(self.consumer_key, str) or not self.consumer_key.strip()):
            raise ValueError("model consumer key must be a nonempty Runtime binding")
        if self.max_output_repairs < 0:
            raise ValueError("output repair budget must be nonnegative")
        if self.output_transport not in (None, "native_tool", "prompted_json"):
            raise ValueError("unsupported structured output transport")
        if not self.context_projection_ref.strip():
            raise ValueError(
                "model request requires an explicit context projection reference"
            )
        if self.context_projection_ref.startswith("inline:"):
            raise ValueError("inline model context bypass is forbidden")
        action_names = [item.name for item in self.action_definitions]
        if len(action_names) != len(set(action_names)):
            raise ValueError("model action definitions require unique wire names")
        if self.kind == "tool_calling" and not self.action_definitions and self.action_choice != "none":
            raise ValueError("a native step without actions must explicitly disable tool calls")
        if self.kind != "tool_calling" and (
            self.action_definitions or self.action_choice is not None
        ):
            raise ValueError(
                "model action definitions and choice are valid only for tool-calling requests"
            )
        if self.output_transport is not None and (
            self.kind != "structured"
            or self.response_format is not None
            or self.action_definitions
            or self.action_choice is not None
        ):
            raise ValueError(
                "explicit output transport requires a structured request without "
                "response_format or business action definitions"
            )


def model_request_digest(request: StructuredModelRequest[Any]) -> str:
    """Bind continuation to the complete original typed invocation contract."""
    canonical = json.dumps(
        {
            "operation": request.operation,
            "version": request.version,
            "messages": request.messages,
            "output_type": (
                f"{request.output_type.__module__}.{request.output_type.__qualname__}"
                if request.kind == "structured" else None
            ),
            "output_schema": (
                request.output_type.model_json_schema()
                if request.kind == "structured" else None
            ),
            "context_projection_ref": request.context_projection_ref,
            "consumer_key": request.consumer_key,
            "sensitivity": request.sensitivity,
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "reasoning_effort": request.reasoning_effort,
            "kind": request.kind,
            "action_definitions": [
                item.model_dump(mode="json") for item in request.action_definitions
            ],
            "action_choice": request.action_choice,
            "response_format": request.response_format,
            "output_transport": request.output_transport,
            "extra_body": request.extra_body,
            "metadata": request.metadata,
            "max_output_repairs": request.max_output_repairs,
            "model_history": [
                item.model_dump(mode="json") for item in request.model_history
            ],
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class _ModelResponseProjection(TypedDict):
    model: str
    provider_response_id: str | None
    assistant_message: ModelAssistantMessage | None
    usage: ModelUsageSample


class ModelStreamProtocolFailure(BaseModel):
    """A sticky stream observation that the final SDK projection can hide."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    choice_index: int = Field(ge=0)
    reason: Literal["role_missing", "role_invalid", "role_conflict"]
    observed_role_values_json: tuple[str, ...] = Field(default=(), max_length=2)

    @model_validator(mode="after")
    def _role_observation_shape(self) -> "ModelStreamProtocolFailure":
        expected = 0 if self.reason == "role_missing" else 1 if self.reason == "role_invalid" else 2
        if len(self.observed_role_values_json) != expected:
            raise ValueError("stream role failure requires its actual minimal observations")
        for value in self.observed_role_values_json:
            json.loads(value)
        return self


class ModelResponseRecord(BaseModel):
    """One complete, paid provider response before any typed decoding.

    The original payload is an immutable JSON string. Consumers obtain fresh
    read projections instead of mutating the persisted provider fact.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    invocation_id: str = Field(min_length=1)
    attempt_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    operation: str = Field(min_length=1)
    request_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    context_projection_ref: str = Field(min_length=1)
    provider_host: str = Field(min_length=1)
    requested_model: str = Field(min_length=1)
    transport_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    model: str = Field(min_length=1)
    provider_response_id: str | None = None
    payload_json: str = Field(min_length=1)
    latency_ms: float = Field(ge=0, allow_inf_nan=False)
    first_byte_ms: AttemptMilliseconds | None = None
    first_delta_ms: AttemptMilliseconds | None = None
    last_delta_ms: AttemptMilliseconds | None = None
    terminal_frame_ms: AttemptMilliseconds | None = None
    usage: ModelUsageSample
    stream_protocol_failures: tuple[ModelStreamProtocolFailure, ...] = ()

    @model_validator(mode="after")
    def _complete_original(self) -> "ModelResponseRecord":
        if len({item.choice_index for item in self.stream_protocol_failures}) != len(self.stream_protocol_failures):
            raise ValueError("stream protocol failures require one first failure per choice")
        projection = self._payload_projection(
            self.payload_json, self.provider_host, self.requested_model, self.transport_id,
        )
        if any(getattr(self, name) != value for name, value in projection.items()
               if name != "assistant_message"):
            raise ValueError("response projections must match the original provider payload")
        return self

    @staticmethod
    def _first_message(envelope: dict[str, Any]) -> dict[str, Any]:
        choices = envelope.get("choices")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            message = choices[0].get("message")
            if isinstance(message, dict):
                return message
        return {}

    @staticmethod
    def _payload_projection(
        payload_json: str, provider_host: str, requested_model: str, transport_id: str | None,
    ) -> _ModelResponseProjection:
        payload = json.loads(payload_json)
        envelope = payload if isinstance(payload, dict) else {}
        projected: _ModelResponseProjection = {
            "model": envelope.get("model") if isinstance(envelope.get("model"), str) and envelope["model"] else requested_model,
            "provider_response_id": envelope.get("id") if isinstance(envelope.get("id"), str) else None,
            "assistant_message": None,
            "usage": ModelUsageSample.from_provider(envelope.get("usage")),
        }
        if message := ModelResponseRecord._first_message(envelope):
            try:
                projected["assistant_message"] = ModelAssistantMessage(
                    provider_host=provider_host,
                    model=requested_model,
                    payload=message,
                    transport_id=transport_id,
                )
            except ValidationError:
                pass
        return projected

    def rejected_output(self) -> ModelRejectedOutput:
        """Extract only public attempted content, even if no native message can pair."""
        def text(value: Any) -> str | None:
            return value if isinstance(value, str) else None

        payload = json.loads(self.payload_json)
        message = self._first_message(payload) if isinstance(payload, dict) else {}
        calls = message.get("tool_calls")
        public_calls = []
        if isinstance(calls, list):
            for call in calls:
                if not isinstance(call, dict):
                    continue
                function = call.get("function")
                function = function if isinstance(function, dict) else {}
                public = ModelRejectedToolCall(id=text(call.get("id")), name=text(function.get("name")),
                                               arguments=text(function.get("arguments")))
                if public.id is not None or public.name is not None or public.arguments is not None:
                    public_calls.append(public)
        return ModelRejectedOutput(invocation_id=self.invocation_id, attempt_id=self.attempt_id,
                                   content=text(message.get("content")), tool_calls=tuple(public_calls))

    @classmethod
    def from_payload_json(
        cls,
        *,
        invocation_id: str,
        attempt_id: str,
        operation: str,
        request_digest: str,
        context_projection_ref: str,
        provider_host: str,
        requested_model: str,
        payload_json: str,
        latency_ms: float,
        transport_id: str | None = None,
        first_byte_ms: float | None = None,
        first_delta_ms: float | None = None,
        last_delta_ms: float | None = None,
        terminal_frame_ms: float | None = None,
        stream_protocol_failures: tuple[ModelStreamProtocolFailure, ...] = (),
    ) -> "ModelResponseRecord":
        projection = cls._payload_projection(payload_json, provider_host, requested_model, transport_id)
        return cls(
            invocation_id=invocation_id,
            attempt_id=attempt_id,
            operation=operation,
            request_digest=request_digest,
            context_projection_ref=context_projection_ref,
            provider_host=provider_host,
            requested_model=requested_model,
            transport_id=transport_id,
            payload_json=payload_json,
            latency_ms=latency_ms,
            first_byte_ms=first_byte_ms,
            first_delta_ms=first_delta_ms,
            last_delta_ms=last_delta_ms,
            terminal_frame_ms=terminal_frame_ms,
            model=projection["model"],
            provider_response_id=projection["provider_response_id"],
            usage=projection["usage"],
            stream_protocol_failures=stream_protocol_failures,
        )

    @property
    def assistant_message(self) -> ModelAssistantMessage | None:
        # Each read is a fresh typed view; callers cannot mutate the original.
        if self.stream_protocol_failures:
            return None
        return self._payload_projection(
            self.payload_json, self.provider_host, self.requested_model, self.transport_id,
        )["assistant_message"]

    @property
    def raw_response(self) -> Any:
        return json.loads(self.payload_json)


class ModelResponseSink(Protocol):
    def __call__(self, record: ModelResponseRecord) -> None: ...


@dataclass(frozen=True, slots=True)
class ModelInvocationRecorder:
    """Invocation-bound persistence supplied by the Conversation owner."""

    archive: Callable[[ModelResponseRecord], None]
    receive: Callable[[ModelResponseRecord], None]
    observe: Callable[[ModelAttemptRecord], None]
    archive_wire: Callable[[str, str], None] | None = None

    def __call__(self, record: ModelResponseRecord) -> None:
        self.receive(record)


class ModelInvocationContinuation(BaseModel):
    """An owner-persisted invocation identity and its ordered paid originals."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    invocation_id: str = Field(min_length=1)
    operation: str = Field(min_length=1)
    request_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    context_projection_ref: str = Field(min_length=1)
    response_records: tuple[ModelResponseRecord, ...] = ()
    attempts: tuple[ModelAttemptRecord, ...] = ()
    previous_step_attempts: tuple[ModelAttemptRecord, ...] = ()
    pending_retry: ModelRetryPlan | None = None
    durable_retry: bool = False
    deadline_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def _record_binding(self) -> "ModelInvocationContinuation":
        attempt_ids: set[str] = set()
        observations = {attempt.attempt_id: attempt for attempt in self.attempts}
        if len(observations) != len(self.attempts):
            raise ValueError("invocation attempt IDs must be unique")
        if self.pending_retry is not None:
            attempt = observations.get(self.pending_retry.failure.attempt_id)
            if not self.durable_retry or attempt is None or not attempt.dispatched:
                raise ValueError("pending retry must belong to this durable invocation")
        for record in self.response_records:
            if (
                record.invocation_id != self.invocation_id
                or record.operation != self.operation
                or record.request_digest != self.request_digest
                or record.context_projection_ref != self.context_projection_ref
            ):
                raise ValueError("response record does not belong to invocation")
            if record.attempt_id in attempt_ids:
                raise ValueError("invocation response attempt IDs must be unique")
            attempt = observations.get(record.attempt_id)
            if attempt is not None and attempt.route is not None and (
                attempt.route.transport_id != record.transport_id
                or attempt.route.model_id != record.requested_model
            ):
                raise ValueError("response record does not match its dispatched transport")
            attempt_ids.add(record.attempt_id)
        return self

    @classmethod
    def for_request(
        cls,
        request: StructuredModelRequest[Any],
        *,
        invocation_id: str,
        response_records: tuple[ModelResponseRecord, ...] = (),
        attempts: tuple[ModelAttemptRecord, ...] = (),
        previous_step_attempts: tuple[ModelAttemptRecord, ...] = (),
        pending_retry: ModelRetryPlan | None = None,
        durable_retry: bool = False,
        deadline_at: AwareDatetime | None = None,
    ) -> "ModelInvocationContinuation":
        return cls(
            invocation_id=invocation_id,
            operation=request.operation,
            request_digest=model_request_digest(request),
            context_projection_ref=request.context_projection_ref,
            response_records=response_records,
            attempts=attempts,
            previous_step_attempts=previous_step_attempts,
            pending_retry=pending_retry,
            durable_retry=durable_retry,
            deadline_at=deadline_at,
        )

    def validate_request(self, request: StructuredModelRequest[Any]) -> None:
        if (
            self.operation != request.operation
            or self.context_projection_ref != request.context_projection_ref
            or self.request_digest != model_request_digest(request)
        ):
            raise ValueError("model invocation continuation request binding mismatch")


def sealed_context_projection_ref(
    *,
    purpose: str,
    messages: list[dict[str, Any]],
    model_history: tuple[ModelHistoryEntry, ...] = (),
) -> str:
    """Create a content-addressed ref for an already bounded service context.

    Agent-runtime calls should use the audited ``ContextProjection.projection_id``.
    This seal is for bounded application services whose complete input is the
    message list itself; changing any visible input creates a different ref.
    """
    canonical = json.dumps(
        {"purpose": purpose, "messages": messages,
         **({"model_history": [item.model_dump(mode="json") for item in model_history]}
            if model_history else {})},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"sealed-context:v1:{digest}"


@dataclass(frozen=True, slots=True)
class StructuredModelResponse(Generic[StructuredOutputT]):
    value: StructuredOutputT
    model: str
    latency_ms: float
    content: str = ""
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    response_records: tuple[ModelResponseRecord, ...] = ()
    action_invocations: tuple[ModelActionInvocation, ...] = ()
    retry_attempts: int = 0
    retry_errors: list[str] = field(default_factory=list)
    assistant_message: ModelAssistantMessage | None = None
    protocol_exchanges: tuple[ModelToolExchange, ...] = ()

    def __post_init__(self) -> None:
        if self.value is not None and self.action_invocations:
            raise ValueError(
                "model response cannot contain both typed output and action invocations"
            )
        if self.response_records:
            first = self.response_records[0]
            ModelInvocationContinuation(
                invocation_id=first.invocation_id, operation=first.operation,
                request_digest=first.request_digest,
                context_projection_ref=first.context_projection_ref,
                response_records=self.response_records,
            )
            object.__setattr__(self, "model", self.response_records[-1].model)
            usage = summarize_model_usage(record.usage for record in self.response_records)
            object.__setattr__(self, "input_tokens", usage.input_tokens.complete(usage.attempts))
            object.__setattr__(self, "output_tokens", usage.output_tokens.complete(usage.attempts))
            object.__setattr__(self, "total_tokens", usage.total_tokens.tokens)
            object.__setattr__(self, "latency_ms", round(sum(item.latency_ms for item in self.response_records), 2))

    @property
    def raw_response(self) -> Any:
        return self.response_records[-1].raw_response if self.response_records else None


class StructuredModelClient(Protocol):
    def measure_capacity(self, request: StructuredModelRequest[Any]) -> ModelCapacityCheck | None:
        """Measure a text/native-action wire request without IO; enforce configured hard limits."""
        ...

    def generate(
        self,
        request: StructuredModelRequest[StructuredOutputT],
        *,
        response_sink: ModelResponseSink | None = None,
        continuation: ModelInvocationContinuation | None = None,
        before_send: Callable[[ModelCapacityCheck | None], None] | None = None,
    ) -> StructuredModelResponse[StructuredOutputT]: ...


@dataclass(frozen=True, slots=True)
class ModelInfo:
    """Public capabilities and resolved controls for a single adapter generation."""

    provider: str
    option: ModelRouteOption
    route: ModelDispatchRoute
    capacity: ModelCapacityConfig | None
    retry_policy: ModelRetryPolicy
    output_transport: Literal["json_schema", "json_object"]
    fixed: bool


@dataclass(frozen=True, slots=True)
class ModelDelta:
    attempt_id: str
    ordinal: int
    choice: int
    kind: Literal["text", "reasoning", "tool_call"]
    content: str = field(repr=False)
    tool_index: int | None = None
    tool_id: str | None = None
    tool_name: str | None = None

    @property
    def meaningful(self) -> bool:
        return bool(self.content or self.tool_name)


@dataclass(frozen=True, slots=True)
class StreamUsage:
    attempt_id: str
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None


@dataclass(frozen=True, slots=True)
class StreamFinish:
    outcome: Literal["completed", "retry_pending", "failed", "aborted"]


StreamChunk = ModelDelta | StreamUsage | StreamFinish
StreamConsumer = Callable[[StreamChunk], None]


class PreparedModelCall(StructuredModelClient, Protocol):
    """Measure candidates locally and submit one logical invocation."""

    @property
    def info(self) -> ModelInfo: ...

    def stream(
        self, request: StructuredModelRequest[StructuredOutputT], *, consume: StreamConsumer,
        response_sink: ModelResponseSink | None = None,
        continuation: ModelInvocationContinuation | None = None,
        before_send: Callable[[ModelCapacityCheck | None], None] | None = None,
    ) -> StructuredModelResponse[StructuredOutputT]: ...


class ModelCatalog(Protocol):
    def default_selection(self) -> ModelSelection: ...

    def list_models(self, principal: AuthenticatedPrincipal) -> tuple[ModelRouteOption, ...]: ...

    def resolve_model_info(self, selection: ModelSelection, *, principal: AuthenticatedPrincipal) -> ModelInfo: ...

    def list_providers(self, principal: AuthenticatedPrincipal) -> tuple[str, ...]: ...

    def refresh(self) -> None: ...

    @property
    def has_fixed_model(self) -> bool: ...

    def transport_identity(self, selection: ModelSelection, *, principal: AuthenticatedPrincipal) -> str: ...


class ModelRuntime(Protocol):
    @property
    def catalog(self) -> ModelCatalog: ...

    def prepare_fixed(self) -> PreparedModelCall: ...

    def prepare_call(self, selection: ModelSelection, *, principal: AuthenticatedPrincipal,
                expected_transport_id: str | None = None) -> PreparedModelCall: ...

    def recover(
        self,
        request: StructuredModelRequest[StructuredOutputT],
        *,
        continuation: ModelInvocationContinuation,
        response_sink: ModelResponseSink | None = None,
    ) -> StructuredModelResponse[StructuredOutputT] | None: ...


class ModelCallIntent(BaseModel):
    call_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    purpose: str
    operation: str
    context_projection_ref: str
    sensitivity: Literal["public", "internal", "confidential", "restricted"] = (
        "internal"
    )
    structured_output_contract: str
    max_output_tokens: int | None = Field(ge=1)


class ModelEgressDestination(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    transport_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    trust: Literal["external", "local"]


class ModelInvocationGrant(BaseModel):
    grant_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    call_id: str
    purpose: str
    provider: str
    model: str
    destination: ModelEgressDestination | None = None
    region: str | None = None
    allowed_egress: Literal["none", "metadata", "content", "sensitive"] = "content"
    context_projection_ref: str
    max_output_tokens: int | None
    policy_revision: str = "v1"


class ModelInvocationDenial(BaseModel):
    call_id: str
    reason_code: str
    message: str


__all__ = [
    "ModelAttemptRecord",
    "ModelDispatchRoute",
    "ModelRouteOption",
    "ModelSelection",
    "ModelSelectionUnavailable",
    "PreparedModelCall",
    "ModelCatalog",
    "ModelRuntime",
    "ModelInfo",
    "ModelDelta",
    "StreamChunk",
    "StreamConsumer",
    "StreamFinish",
    "StreamUsage",
    "ModelAssistantMessage",
    "ModelToolResult",
    "ModelToolExchange",
    "ModelRuntimeFeedback",
    "ModelRejectedOutput",
    "ModelUserHistoryMessage",
    "ModelHistoryEntry",
    "ModelActionDefinition",
    "ModelActionInvocation",
    "ModelActionKind",
    "ModelResponseRecord",
    "ModelUsageSample",
    "ModelStreamProtocolFailure",
    "ModelResponseSink",
    "ModelInvocationContinuation",
    "model_request_digest",
    "ModelCallIntent",
    "ModelInvocationDenial",
    "ModelInvocationGrant",
    "ModelReasoningEffort",
    "ModelInvocationUnavailable",
    "ModelCapacityCheck",
    "ModelCapacityRefused",
    "ModelHistoryRefused",
    "PROVIDER_DIAGNOSTIC_MAX_CHARS",
    "ProviderFailureDiagnostics",
    "ProviderExceptionFrame",
    "ModelTransportDiagnostics",
    "StructuredOutputFailure",
    "StructuredOutputFailureCode",
    "ModelRequestKind",
    "StructuredModelClient",
    "StructuredModelRequest",
    "StructuredModelResponse",
    "StructuredOutputT",
    "sealed_context_projection_ref",
]
