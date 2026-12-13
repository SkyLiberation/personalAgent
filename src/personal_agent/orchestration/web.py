"""Select exactly one page provider and, when enabled, one search provider."""

from langchain_core.tools import BaseTool

from personal_agent.application.capture.ports import UrlCaptureProvider
from personal_agent.application.capture.service import CaptureService
from personal_agent.infra.web.anysearch import AnySearchWebSearchProvider
from personal_agent.infra.web.builtin import BuiltinUrlCaptureProvider
from personal_agent.infra.web.firecrawl import FirecrawlUrlCaptureProvider
from personal_agent.infra.web.serpapi import SerpApiWebSearchProvider
from personal_agent.infra.web.tavily import TavilyWebSearchProvider
from personal_agent.kernel.config import Settings
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.tools.web_read import build_web_read_tool
from personal_agent.tools.web_search import build_web_search_tool


def web_reader(settings: Settings, prompts: PromptCatalog) -> BaseTool:
    provider: UrlCaptureProvider
    if settings.url_capture_provider == "firecrawl":
        provider = FirecrawlUrlCaptureProvider(settings.firecrawl, prompts=prompts)
    else:
        provider = BuiltinUrlCaptureProvider(prompts=prompts)
    return build_web_read_tool(
        CaptureService(provider), allowed_domains=settings.web_search.allowed_domains, prompts=prompts,
    )


def web_search(settings: Settings, prompts: PromptCatalog) -> BaseTool | None:
    if not settings.web_search_available:
        return None
    config = settings.web_search
    providers = {
        provider.name: provider
        for provider in (AnySearchWebSearchProvider, SerpApiWebSearchProvider, TavilyWebSearchProvider)
    }
    factory = providers.get(config.provider.strip().lower())
    if factory is None:
        raise ValueError(f"Unsupported web search provider: {config.provider}")
    return build_web_search_tool(factory(config), allowed_domains=config.allowed_domains, prompts=prompts)
