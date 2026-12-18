"""Scope the prompt service to a deployment and release registered providers on exit."""

from collections.abc import Iterator

from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.plugin_api import Plugin

from .assembly import SystemPrompt


def system_prompt(catalog: PromptCatalog) -> Iterator[SystemPrompt]:
    service = SystemPrompt(catalog)
    try:
        yield service
    finally:
        service.close()


PLUGIN = Plugin(host_services=(system_prompt,))
