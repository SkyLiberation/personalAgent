"""Local structured-response parsing diagnostics."""
import logging

from personal_agent.kernel.logging_utils import log_event

logger = logging.getLogger(__name__)


def log_llm_parse(
    *,
    prompt_name: str,
    prompt_version: str = "v1",
    model: str,
    parse_ok: bool,
    parse_schema: str = "",
    parse_error: str = "",
    latency_ms: float | None = None,
) -> None:
    log_event(
        logger,
        logging.INFO if parse_ok else logging.WARNING,
        "llm.parse",
        prompt_name=prompt_name,
        prompt_version=prompt_version,
        model=model,
        parse_schema=parse_schema or None,
        parse_ok=parse_ok,
        parse_error=parse_error[:500] if parse_error else None,
        latency_ms=latency_ms,
    )
