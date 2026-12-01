from __future__ import annotations

from personal_agent.application.capture.models import UrlCaptureResult


class UrlCaptureProvider:
    name = "base"

    def can_handle(self, url: str) -> bool:
        raise NotImplementedError

    def capture(self, url: str) -> UrlCaptureResult:
        raise NotImplementedError
