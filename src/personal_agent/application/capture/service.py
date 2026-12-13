"""Validate a page address and request its body from the configured provider."""

import logging
from urllib.parse import urlparse

from .models import UrlCaptureResult
from .ports import CaptureError, UrlCaptureProvider

logger = logging.getLogger(__name__)


class CaptureService:
    def __init__(self, provider: UrlCaptureProvider) -> None:
        self._provider = provider

    def capture_url(self, raw_url: str) -> UrlCaptureResult:
        url = raw_url.strip()
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise CaptureError("Only http/https URLs are supported for link capture.")
        result = self._provider.capture(url)
        logger.info("URL capture completed provider=%s url=%s", result.provider, url)
        return result
