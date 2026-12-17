"""Standalone evaluation composition without the conversation host or session storage."""

from personal_agent.capabilities.contracts.model import StructuredModelClient
from personal_agent.capabilities.contracts.model_failure import RequestRecovery
from personal_agent.capabilities.model_resolution import GovernedModelClient
from personal_agent.infra.model_providers import (
    ModelAdapter,
    register_adapters,
    resolve_adapter,
)
from personal_agent.infra.model_retry import retry_handler
from personal_agent.infra.structured_model import (
    FullTracePayloadPolicy,
    JsonObjectStructuredAdapter,
    ObservedStructuredModelClient,
    RedactedTracePayloadPolicy,
    StrictJsonSchemaAdapter,
    TracePayloadPolicy,
)
from personal_agent.kernel.config_models import LangSmithConfig, StructuredConfig
from personal_agent.kernel.model_provider import ModelProvider, ModelProviderPolicy
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS

from .provider_plugins import PROVIDER_FACTORIES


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
    transport = JsonObjectStructuredAdapter if config.output_transport == "json_object" else StrictJsonSchemaAdapter
    client: StructuredModelClient = transport(
        config, adapter=adapter, provider_policy=adapter.parameters(), prompts=prompts,
        recovery=RequestRecovery((retry_handler(),)),
    )
    if observability.enabled:
        policy: TracePayloadPolicy = (
            FullTracePayloadPolicy()
            if observability.upload_inputs
            else RedactedTracePayloadPolicy()
        )
        client = ObservedStructuredModelClient(client, policy)
    return GovernedModelClient(client, provider=adapter.provider, model=config.model)
