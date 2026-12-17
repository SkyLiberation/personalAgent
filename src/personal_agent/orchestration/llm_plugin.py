"""Deployment-scoped LLM provider bindings and authorized session selection."""

from collections.abc import Iterator

from personal_agent.application.conversation.session_model import (
    SessionModelPort,
    SessionModels,
)
from personal_agent.capabilities.contracts.model import ModelRuntime
from personal_agent.capabilities.contracts.model_failure import RequestRecovery
from personal_agent.infra.model_providers import ModelAdapter
from personal_agent.infra.session_model_catalog import LlmRuntime
from personal_agent.kernel.config import Settings
from personal_agent.kernel.prompt_registry import PromptCatalog

from .session_host import SessionHost


def build_llm(settings: Settings, prompts: PromptCatalog, adapters: list[ModelAdapter],
              recovery: RequestRecovery) -> Iterator[ModelRuntime]:
    runtime = LlmRuntime(settings, adapters, prompts=prompts, recovery=recovery)
    try:
        yield runtime
    finally:
        runtime.close()


def session_models(store: SessionModelPort, runtime: ModelRuntime, host: SessionHost) -> SessionModels:
    return SessionModels(store, runtime, host.preflight_web)
