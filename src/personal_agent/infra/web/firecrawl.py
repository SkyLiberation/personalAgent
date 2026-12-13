from __future__ import annotations

import json
import logging
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from pydantic import BaseModel, ConfigDict, ValidationError

from personal_agent.application.capture.models import UrlCaptureResult
from personal_agent.application.capture.ports import CaptureError, UrlCaptureProvider
from personal_agent.kernel.config_models import FirecrawlConfig
from personal_agent.kernel.prompt_registry import PromptCatalog

from .response import read_response


class _FirecrawlData(BaseModel):
    model_config = ConfigDict(extra="ignore")
    markdown: str


class _FirecrawlResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")
    data: _FirecrawlData


class FirecrawlUrlCaptureProvider(UrlCaptureProvider):
    name = "firecrawl"

    def __init__(self, config: FirecrawlConfig, *, prompts: PromptCatalog) -> None:
        self._config = config
        self._prompts = prompts
        self.logger = logging.getLogger(__name__)

    def capture(self, url: str) -> UrlCaptureResult:
        if not self._config.api_key:
            raise RuntimeError("No URL capture provider is available.")
        base_url = self._config.base_url.rstrip("/")
        payload = {
            "url": url,
            "formats": ["markdown"],
            "onlyMainContent": True,
        }
        request = Request(
            f"{base_url}/v2/scrape",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._config.api_key}",
            },
            method="POST",
        )
        timeout_seconds = max(5, self._config.timeout_ms / 1000)
        self.logger.info("Firecrawl scrape requested url=%s base_url=%s", url, base_url)
        try:
            with urlopen(request, timeout=timeout_seconds) as response:
                raw = read_response(response, prompts=self._prompts)
        except HTTPError as exc:
            detail = exc.read(240).decode("utf-8", errors="replace") if getattr(exc, "fp", None) else ""
            suffix = f" - {detail[:240]}" if detail else ""
            raise CaptureError(f"Firecrawl scrape failed: HTTP {exc.code}{suffix}") from exc
        except URLError as exc:
            raise CaptureError(f"Firecrawl scrape failed: {exc.reason}") from exc

        try:
            captured = _FirecrawlResponse.model_validate_json(raw)
        except ValidationError as exc:
            raise CaptureError("Firecrawl returned invalid JSON.") from exc

        markdown = captured.data.markdown
        if not markdown.strip():
            raise CaptureError("Firecrawl did not return readable markdown content.")

        return UrlCaptureResult(url=url, text=markdown, provider=self.name)
