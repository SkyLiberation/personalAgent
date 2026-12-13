from __future__ import annotations

from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from personal_agent.application.capture.models import UrlCaptureResult
from personal_agent.application.capture.ports import CaptureError, UrlCaptureProvider
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS

from .html import extract_html_text
from .response import read_response


class BuiltinUrlCaptureProvider(UrlCaptureProvider):
    name = "builtin"

    def __init__(self, *, prompts: PromptCatalog = DEFAULT_PROMPTS) -> None:
        self._prompts = prompts

    def capture(self, url: str) -> UrlCaptureResult:
        request = Request(
            url,
            headers={
                "User-Agent": "personal-agent/0.1 (+https://local.agent)",
                "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.1",
            },
        )
        try:
            with urlopen(request, timeout=12) as response:
                body = read_response(response, prompts=self._prompts)
                content_type = response.headers.get_content_type()
                charset = response.headers.get_content_charset() or "utf-8"
        except HTTPError as exc:
            raise CaptureError(f"Failed to fetch URL: HTTP {exc.code}") from exc
        except URLError as exc:
            raise CaptureError(f"Failed to fetch URL: {exc.reason}") from exc

        text = body.decode(charset, errors="replace")
        if content_type in {"text/plain", "text/markdown"}:
            if not text.strip():
                raise CaptureError("The URL returned an empty text document.")
            return UrlCaptureResult(url=url, text=text, provider=self.name)

        extracted = extract_html_text(text)
        if not extracted:
            raise CaptureError("No readable text content could be extracted from the URL.")
        return UrlCaptureResult(url=url, text=extracted, provider=self.name)
