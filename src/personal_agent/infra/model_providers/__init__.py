"""Explicit provider assembly; SDK consumers receive the selected policy."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from personal_agent.kernel.model_provider import (
    ModelProvider,
    ModelProviderConfigurationError,
    ModelProviderPolicy,
    resolve_model_provider,
)

from .deepseek import DeepSeekPolicy
from .failure import ProviderFailureRule
from .mimo import MiMoPolicy
from .minimax import MiniMaxPolicy, minimax_failure
from .openai_compatible import OpenAICompatiblePolicy


@dataclass(frozen=True, slots=True)
class ProviderFactory:
    parameters: Callable[[], ModelProviderPolicy]
    failure: ProviderFailureRule | None = None


ProviderFactories = Mapping[str, ProviderFactory]
DEFAULT_PROVIDER_FACTORIES: ProviderFactories = MappingProxyType({
    "openai_compatible": ProviderFactory(OpenAICompatiblePolicy),
    "minimax": ProviderFactory(MiniMaxPolicy, minimax_failure),
    "mimo": ProviderFactory(MiMoPolicy),
    "deepseek": ProviderFactory(DeepSeekPolicy),
})


def resolve_provider_factory(
    *, base_url: str | None, provider: ModelProvider | None = None,
    factories: ProviderFactories = DEFAULT_PROVIDER_FACTORIES,
) -> ProviderFactory:
    name = resolve_model_provider(base_url, provider)
    try:
        return factories[name]
    except KeyError as exc:
        raise ModelProviderConfigurationError(f"unregistered model provider: {name!r}") from exc


def build_provider_policy(
    *, base_url: str | None, provider: ModelProvider | None = None,
    factories: ProviderFactories = DEFAULT_PROVIDER_FACTORIES,
) -> ModelProviderPolicy:
    return resolve_provider_factory(base_url=base_url, provider=provider, factories=factories).parameters()
