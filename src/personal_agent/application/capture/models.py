from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class UrlCaptureResult:
    url: str
    text: str
    provider: str
