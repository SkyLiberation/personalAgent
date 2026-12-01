from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


def local_now() -> datetime:
    return datetime.now().astimezone()


class WebSearchResult(BaseModel):
    """A single web search hit from an external provider."""
    title: str
    url: str
    snippet: str
    source: str = "web_search"
    published_at: str | None = None
