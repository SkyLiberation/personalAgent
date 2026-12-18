"""Interpret OpenAI-compatible provider error responses at the SDK boundary."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from math import isfinite
import re

import httpx
from openai import APIConnectionError, APITimeoutError

from personal_agent.capabilities.contracts.model_failure import ProviderFailure, ProviderFailureReason


@dataclass(frozen=True, slots=True)
class ProviderError:
    status: int | None
    code: str
    error_type: str
    message: str


ProviderFailureRule = Callable[[ProviderError], ProviderFailureReason | None]

_CONTEXT_CODES = {"context_length_exceeded", "context_window_exceeded", "context_overflow", "input_too_long"}
_CONTEXT_MESSAGE = re.compile(
    r"maximum context length is \d+ tokens|context (?:window|length)(?: limit)? (?:was )?exceeded"
    r"|\bcontext (?:window|length) exceeds (?:the )?limit\b"
    r"|exceeds (?:the |its )?(?:maximum )?(?:model )?context (?:window|length)(?: limit)?"
    r"|(?:request|prompt|input|messages?) (?:is |are )?too (?:large|long) for "
    r"(?:(?:this|the) )?(?:model(?:'s)? )?context window",
    re.IGNORECASE,
)


def _retry_delay(value: str | None, observed_at: datetime) -> float | None:
    if value is None:
        return None
    value = value.strip()
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        delay = float(value)
        return delay if isfinite(delay) else None
    try:
        date = parsedate_to_datetime(value)
    except (ValueError, IndexError, OverflowError):
        return None
    return max(0, (date - observed_at).total_seconds()) if date.tzinfo is not None else None


def _typed_text(value: object) -> str:
    return str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else ""


def provider_error_detail(exc: Exception) -> tuple[Mapping[str, object], Mapping[str, object]]:
    """Read a nested HTTP error or the SDK's already-unwrapped stream error."""
    raw = getattr(exc, "body", None)
    envelope = raw if isinstance(raw, Mapping) else {}
    nested = envelope.get("error", envelope)
    return envelope, nested if isinstance(nested, Mapping) else {}


def _http_reason(error: ProviderError) -> ProviderFailureReason:
    status, codes = error.status, {error.code, error.error_type}
    if codes & {"content_filter", "content_policy_violation"}:
        return "content_rejected"
    if status in {401, 403} or codes & {"authentication_error", "permission_error", "invalid_api_key"}:
        return "authentication"
    if status == 402 or codes & {"insufficient_quota", "quota_exhausted", "insufficient_balance"}:
        return "quota_exhausted"
    if status == 429 or "rate_limit_error" in codes:
        return "rate_limit"
    if status in {None, 400, 413, 422} and (codes & _CONTEXT_CODES or _CONTEXT_MESSAGE.search(error.message)):
        return "context_overflow"
    if status in {400, 413, 422} or "invalid_request_error" in codes:
        return "invalid_request"
    if status == 408:
        return "timeout"
    if status in {425, 500, 502, 503, 504} or codes & {"api_error", "overloaded_error"}:
        return "temporarily_unavailable"
    return "transport_error" if status is None else "rejected"


def classify_provider_failure(
    exc: Exception, *, attempt_id: str, provider_rule: ProviderFailureRule | None,
    observed_at: datetime | None = None,
) -> ProviderFailure:
    now = observed_at or datetime.now(UTC)
    status = getattr(exc, "status_code", None)
    status = status if type(status) is int and 100 <= status <= 599 else None
    response = getattr(exc, "response", None)
    headers = response.headers if response is not None else {}
    if isinstance(exc, (APITimeoutError, httpx.TimeoutException)):
        reason = "timeout"
    elif isinstance(exc, (APIConnectionError, httpx.TransportError)):
        reason = "connection"
    else:
        _, detail = provider_error_detail(exc)
        error = ProviderError(status, _typed_text(detail.get("code")).lower(),
                              _typed_text(detail.get("type")).lower(), _typed_text(detail.get("message")))
        specific = provider_rule(error) if provider_rule is not None else None
        reason = specific or _http_reason(error)
    return ProviderFailure(reason=reason, status_code=status, attempt_id=attempt_id, observed_at=now,
                           retry_after_seconds=_retry_delay(headers.get("retry-after"), now))
