"""Explicit provider assembly; SDK consumers receive the selected policy."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Protocol
from urllib.parse import urlparse

from personal_agent.capabilities.contracts.model import (
    ModelCallIntent,
    ModelCapacityCheck,
    ModelDelta,
    ModelDispatchRoute,
    ModelInvocationContinuation,
    ModelResponseRecord,
    ModelResponseSink,
    StreamUsage,
    StructuredModelRequest,
)
from personal_agent.capabilities.contracts.model_failure import ModelRetryPolicy
from personal_agent.kernel.config_models import (
    SessionModelRouteConfig,
    StructuredConfig,
)
from personal_agent.kernel.model_provider import (
    ModelProvider,
    ModelProviderConfigurationError,
    ModelProviderPolicy,
    resolve_model_provider,
)
from personal_agent.kernel.prompt_registry import PromptCatalog

from .failure import ProviderFailureRule


@dataclass(frozen=True, slots=True)
class ModelSend:
    """One physical attempt. The original request owns the digest even during protocol repair."""

    request: StructuredModelRequest[Any]
    chat_request: StructuredModelRequest[Any]
    invocation: ModelInvocationContinuation
    response_sink: ModelResponseSink | None
    before_send: Callable[[ModelCapacityCheck | None], None] | None
    emit: Callable[[ModelDelta | StreamUsage], None] | None
    protocol_repair_no: int
    retry_of_attempt_id: str | None = None

    @property
    def stream(self) -> bool:
        return self.emit is not None or self.request.kind in {"structured", "tool_calling"}


class ModelTransport(Protocol):
    """Measure the encoded request or perform exactly one authorized attempt."""

    def measure_capacity(self, request: StructuredModelRequest[Any], *, stream: bool) -> ModelCapacityCheck | None: ...

    def send(self, attempt: ModelSend) -> ModelResponseRecord: ...


@dataclass(frozen=True, slots=True)
class AdapterBinding:
    adapter: ModelAdapter
    config: StructuredConfig = field(repr=False)
    policy: ModelProviderPolicy
    prompts: PromptCatalog
    route: ModelDispatchRoute | None
    authorize: Callable[[ModelCallIntent], None] | None
    trust_environment: bool

    @property
    def provider_host(self) -> str:
        return urlparse(self.config.base_url or "").hostname or ""

    @property
    def transport_id(self) -> str | None:
        return self.route.transport_id if self.route is not None else None

    @property
    def retry_limit(self) -> int:
        return self.route.transport_retry_limit if self.route else max(0, self.config.max_retries)


@dataclass(frozen=True, slots=True)
class ModelAdapter:
    provider: ModelProvider
    parameters: Callable[[], ModelProviderPolicy]
    failure: ProviderFailureRule | None = None
    connect: Callable[[AdapterBinding], ModelTransport] | None = None
    retry: ModelRetryPolicy = ModelRetryPolicy()
    discover: Callable[[], tuple[SessionModelRouteConfig, ...]] | None = None


def register_adapters(contributions: Iterable[ModelAdapter]) -> Mapping[str, ModelAdapter]:
    registered: dict[str, ModelAdapter] = {}
    for adapter in contributions:
        name = resolve_model_provider(None, adapter.provider)
        if name in registered:
            raise ModelProviderConfigurationError(f"duplicate model adapter: {name!r}")
        registered[name] = adapter
    return MappingProxyType(registered)


def resolve_adapter(
    *, base_url: str | None, provider: ModelProvider | None = None,
    adapters: Mapping[str, ModelAdapter],
) -> ModelAdapter:
    name = resolve_model_provider(base_url, provider)
    try:
        return adapters[name]
    except KeyError as exc:
        raise ModelProviderConfigurationError(f"unregistered model provider: {name!r}") from exc
