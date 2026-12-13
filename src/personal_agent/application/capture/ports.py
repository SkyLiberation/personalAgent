"""Operations used by search tools and the page capture use case."""

from typing import Protocol

from personal_agent.kernel.models import WebSearchResult

from .models import UrlCaptureResult


class WebSearchProvider(Protocol):
    def search(self, query: str, limit: int = 5) -> list[WebSearchResult]: ...


class UrlCaptureProvider(Protocol):
    def capture(self, url: str) -> UrlCaptureResult: ...


class CaptureError(Exception):
    """The selected provider cannot deliver readable content for this URL."""
