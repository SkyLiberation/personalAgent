"""Standalone evaluation composition without the conversation host or session storage."""

from personal_agent.capabilities.contracts.model import StructuredModelClient
from personal_agent.capabilities.contracts.model_failure import RequestRecovery
from personal_agent.capabilities.model_resolution import GovernedModelClient
from personal_agent.infra.model_providers import (
    AdapterBinding,
    ModelAdapter,
    register_adapters,
    resolve_adapter,
)
from personal_agent.kernel.config_models import LangSmithConfig, StructuredConfig
from personal_agent.kernel.model_provider import ModelProvider, ModelProviderPolicy
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS
from personal_agent.plugins.llm.llm.infra.generation import ModelGeneration
from personal_agent.plugins.llm.llm.infra.observation import (
    ObservedStructuredModelClient,
    trace_payload_policy,
)
from personal_agent.plugins.llm.providers import PROVIDER_FACTORIES
from personal_agent.plugins.llm.retry import retry_handler


def _adapter(base_url: str | None, provider: ModelProvider | None) -> ModelAdapter:
    adapters = register_adapters(factory() for factory in PROVIDER_FACTORIES.values())
    return resolve_adapter(base_url=base_url, provider=provider, adapters=adapters)


def build_provider_policy(*, base_url: str | None, provider: ModelProvider | None) -> ModelProviderPolicy:
    return _adapter(base_url, provider).parameters()


def build_structured_model_client(
    config: StructuredConfig,
    observability: LangSmithConfig,
    *,
    prompts: PromptCatalog = DEFAULT_PROMPTS,
) -> StructuredModelClient | None:
    """Select the configured provider/model structured-output capability."""
    if not (config.api_key and config.base_url and config.model):
        return None
    adapter = _adapter(config.base_url, config.provider)
    binding = AdapterBinding(
        adapter=adapter, config=config.model_copy(deep=True), policy=adapter.parameters(), prompts=prompts,
        route=None, authorize=None, trust_environment=True,
    )
    client: StructuredModelClient = ModelGeneration.prepare(binding, RequestRecovery((retry_handler(),)))
    if (policy := trace_payload_policy(observability)) is not None:
        client = ObservedStructuredModelClient(client, policy)
    return GovernedModelClient(client, provider=adapter.provider, model=config.model)
