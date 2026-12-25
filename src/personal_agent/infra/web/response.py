"""Read the bounded response shared by the page providers."""

from personal_agent.application.capture.ports import CaptureError
from personal_agent.application.capture.web_source import MAX_URL_RESPONSE_BYTES


def read_response(response) -> bytes:
    body = response.read(MAX_URL_RESPONSE_BYTES + 1)
    if len(body) > MAX_URL_RESPONSE_BYTES:
        raise CaptureError('The web response exceeds the 4 MiB capacity; the body was not delivered.')
    return body
