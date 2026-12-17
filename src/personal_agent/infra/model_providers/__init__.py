"""Explicit provider assembly; SDK consumers receive the selected policy."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Protocol

from personal_agent.capabilities.contracts.model import (
    ModelCallIntent,
    ModelCapacityCheck,
    ModelDelta,
    ModelDispatchRoute,
    ModelInvocationContinuation,
    ModelResponseSink,
    StreamUsage,
    StructuredModelClient,
    StructuredModelRequest,
    StructuredModelResponse,
    StructuredOutputT,
)
from personal_agent.capabilities.contracts.model_failure import (
    ModelRetryPolicy,
    RequestRecovery,
)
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


class ModelTransport(StructuredModelClient, Protocol):
    """A transport consumes one initial binding, refreshing it only for a new physical send."""

    def generate(
        self, request: StructuredModelRequest[StructuredOutputT], *,
        response_sink: ModelResponseSink | None = None,
        continuation: ModelInvocationContinuation | None = None,
        before_send: Callable[[ModelCapacityCheck | None], None] | None = None,
        dispatch_adapter: Callable[[], ModelTransport] | None = None,
        emit: Callable[[ModelDelta | StreamUsage], None] | None = None,
    ) -> StructuredModelResponse[StructuredOutputT]: ...


@dataclass(frozen=True, slots=True)
class AdapterBinding:
    config: StructuredConfig = field(repr=False)
    policy: ModelProviderPolicy
    prompts: PromptCatalog
    route: ModelDispatchRoute | None
    authorize: Callable[[ModelCallIntent], None]
    trust_environment: bool
    recovery: RequestRecovery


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
