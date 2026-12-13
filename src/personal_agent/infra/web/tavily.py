from __future__ import annotations

import json
import logging
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from personal_agent.application.capture.ports import WebSearchProvider
from personal_agent.kernel.config_models import WebSearchConfig
from personal_agent.kernel.models import WebSearchResult

logger = logging.getLogger(__name__)


class TavilyWebSearchProvider(WebSearchProvider):
    """Call Tavily /search to find web pages matching a query.

    Only active when the configured web search API key is present. A valid empty
    result is distinct from a rejected or unavailable provider call.
    """

    name = "tavily"

    def __init__(self, config: WebSearchConfig) -> None:
        self._config = config

    def search(self, query: str, limit: int = 5) -> list[WebSearchResult]:
        base_url = (self._config.base_url or "https://api.tavily.com").rstrip("/")
        payload: dict[str, Any] = {
            "query": query,
            "max_results": min(limit, 10),
            "search_depth": "basic",
            "include_answer": False,
        }
        request = Request(
            f"{base_url}/search",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._config.api_key}",
            },
            method="POST",
        )
        timeout_seconds = max(5, self._config.timeout_ms / 1000)

        try:
            with urlopen(request, timeout=timeout_seconds) as response:
                body = response.read().decode("utf-8")
                data = json.loads(body)
        except HTTPError as exc:
            detail = exc.read()[:500]
            logger.error(
                "Tavily search HTTP %s for query=%s: %s",
                exc.code,
                query[:80],
                detail,
            )
            message = f"Tavily search rejected the request with HTTP {exc.code}: {detail!r}"
            if exc.code in {401, 403}:
                raise PermissionError(message) from exc
            if exc.code == 429 or exc.code >= 500:
                raise ConnectionError(message) from exc
            raise ValueError(message) from exc
        except URLError as exc:
            logger.error("Tavily search URL error for query=%s: %s", query[:80], exc)
            raise ConnectionError(f"Tavily search is unavailable: {exc}") from exc
        except (json.JSONDecodeError, TypeError) as exc:
            logger.error("Tavily search invalid JSON for query=%s: %s", query[:80], exc)
            raise RuntimeError("Tavily search returned an invalid response") from exc

        results_raw = data.get("results", [])
        if not isinstance(results_raw, list):
            raise RuntimeError("Tavily search response has no results list")

        results: list[WebSearchResult] = []
        for item in results_raw:
            if not isinstance(item, dict):
                continue
            results.append(WebSearchResult(
                title=str(item.get("title", "")),
                url=str(item.get("url", "")),
                snippet=str(item.get("content", item.get("snippet", ""))),
                source="tavily",
                published_at=item.get("published_date") or item.get("publishedAt"),
            ))
        return results
