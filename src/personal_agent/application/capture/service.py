from __future__ import annotations

import logging

from personal_agent.application.capture.models import UrlCaptureResult
from personal_agent.application.capture.providers import (
    BuiltinUrlCaptureProvider,
    FirecrawlUrlCaptureProvider,
    UrlCaptureProvider,
)
from personal_agent.application.capture.utils import validate_capture_url
from personal_agent.kernel.config import Settings
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import create_prompt_catalog


class CaptureService:
    def __init__(
        self,
        settings: Settings,
        logger: logging.Logger | None = None,
        url_providers: list[UrlCaptureProvider] | None = None,
        *, prompts: PromptCatalog | None = None,
    ) -> None:
        self.settings = settings
        self._prompts = prompts if prompts is not None else create_prompt_catalog(settings.prompt_language)
        self.logger = logger or logging.getLogger(__name__)
        self.url_providers = url_providers or self._build_default_url_providers()

    def register_url_provider(self, provider: UrlCaptureProvider, prepend: bool = False) -> None:
        if prepend:
            self.url_providers.insert(0, provider)
            return
        self.url_providers.append(provider)

    def capture_url(self, raw_url: str) -> UrlCaptureResult:
        url = validate_capture_url(raw_url)
        for provider in self.url_providers:
            if not provider.can_handle(url):
                continue
            result = provider.capture(url)
            self.logger.info("URL capture completed provider=%s url=%s", result.provider, url)
            return result
        raise RuntimeError("No URL capture provider is available.")

    def _build_default_url_providers(self) -> list[UrlCaptureProvider]:
        if self.settings.url_capture_provider == "firecrawl":
            return [FirecrawlUrlCaptureProvider(self.settings, self.logger, prompts=self._prompts)]
        return [BuiltinUrlCaptureProvider(prompts=self._prompts)]
