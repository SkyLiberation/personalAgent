"""Own the deployment's LLM catalog, prepared calls and per-driver bindings."""

from collections.abc import Iterator
from dataclasses import dataclass

from personal_agent.capabilities.contracts.model import ModelCatalog, ModelRuntime
from personal_agent.capabilities.contracts.model_failure import (
    RequestErrorHandler,
    RequestRecovery,
)
from personal_agent.capabilities.events import CapabilityEvents
from personal_agent.infra.model_providers import ModelAdapter
from personal_agent.kernel.config import Settings
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.plugin_api import Plugin
from personal_agent.orchestration.session_host import SessionHost
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData
from personal_agent.plugins.core.session_data.operations import StepReservations
from personal_agent.plugins.llm.llm.infra.catalog import ModelRoutes
from personal_agent.plugins.llm.llm.infra.observation import trace_payload_policy
from personal_agent.plugins.llm.llm.infra.runtime import LlmRuntime

from .driver_models import (
    DriverModels,
    OpenStream,
)
from .session_model import (
    SessionModelPort,
    SessionModels,
)

# Only the deployment collects these. Presets consume the assembled services.
MODEL_EXTENSIONS = (ModelAdapter, RequestErrorHandler)


def build_llm(
    settings: Settings, prompts: PromptCatalog, adapters: list[ModelAdapter], recovery: RequestRecovery,
) -> Iterator[ModelRuntime]:
    routes = ModelRoutes(settings, adapters)
    try:
        yield LlmRuntime(routes, prompts, recovery, trace_payload_policy(settings.langsmith))
    finally:
        routes.close()


def model_catalog(runtime: ModelRuntime) -> ModelCatalog:
    return runtime.catalog


def session_models(store: SessionModelPort, catalog: ModelCatalog, host: SessionHost) -> SessionModels:
    return SessionModels(store, catalog, host.preflight_web)


@dataclass(frozen=True, slots=True)
class ModelBindings:
    runtime: ModelRuntime
    journal: ReadonlySessionData
    steps: StepReservations
    events: CapabilityEvents

    def bind(self, open_stream: OpenStream, *, child: bool) -> DriverModels:
        return DriverModels(
            runtime=self.runtime, journal=self.journal, steps=self.steps, open_stream=open_stream,
            events=CapabilityEvents() if child else self.events, session_selection=not child,
        )


PLUGIN = Plugin(host_services=(build_llm, model_catalog, session_models, ModelBindings))
