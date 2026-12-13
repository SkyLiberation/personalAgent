"""Read the bounded response shared by the page providers."""

from personal_agent.application.capture.ports import CaptureError
from personal_agent.application.capture.web_source import MAX_URL_RESPONSE_BYTES
from personal_agent.kernel.prompt_registry import PromptCatalog


def read_response(response, *, prompts: PromptCatalog) -> bytes:
    body = response.read(MAX_URL_RESPONSE_BYTES + 1)
    if len(body) > MAX_URL_RESPONSE_BYTES:
        raise CaptureError(prompts.render('web_source.response_limit'))
    return body
