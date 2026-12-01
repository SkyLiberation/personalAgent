"""Commit a tool's result presentation within the Conversation receipt budget."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pydantic import JsonValue

from personal_agent.application.artifacts.text_coordinates import TextCoordinates
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.tool_result import ToolResultContract, ToolResultRendering, ToolResultView

from .observation_bounds import (
    MAX_TOOL_OBSERVATION_BYTES, fit_observation_preview, select_offload_text,
    serialized_length, serialized_utf8_size, tool_payload_max_bytes,
)


def prepare_tool_result(
    payload: dict[str, Any],
    *,
    contract: ToolResultContract[Any],
    save_original: Callable[[str], ResourceRef],
    fallback_data: dict[str, JsonValue] | None = None,
    text_prefix: str | None = None,
) -> tuple[dict[str, Any], ToolResultView | None]:
    data = payload.get("data")
    rendering = ToolResultRendering()
    if payload.get("ok") or (contract.renders_failure_data and data is not None):
        try:
            rendering = contract.render(data)
        except Exception as error:
            rendering = ToolResultRendering(
                inline_data=fallback_data,
                offloaded_data=fallback_data,
                view=ToolResultView(presentation_error=f"Tool result presentation failed ({type(error).__name__})."),
            )

    view = rendering.view
    if view is not None and text_prefix:
        view = view.model_copy(update={"leading_text": text_prefix})
    inline = payload if rendering.inline_data is None else {**payload, "data": rendering.inline_data}
    if rendering.uses_stream_limits:
        return inline, view
    original_bytes = serialized_utf8_size(payload)
    if original_bytes <= MAX_TOOL_OBSERVATION_BYTES and serialized_utf8_size(inline) <= tool_payload_max_bytes(view):
        return inline, view

    body = rendering.offload_body if rendering.offload_body is not None else select_offload_text(payload)
    retrieval = {
        "original_bytes": original_bytes,
        "original_chars": serialized_length(payload),
    }
    try:
        ref = save_original(body)
    except Exception as error:
        retrieval["unavailable_reason"] = (
            f"Offload failed ({type(error).__name__}); the omitted part cannot be re-read in this turn."
        )
    else:
        retrieval["resource_ref"] = ref.model_dump(mode="json")
        retrieval["total_lines"] = len(TextCoordinates(body).lines)

    fitted = {key: value for key, value in payload.items()
              if key in {"ok", "error", "error_kind", "status"}}
    if rendering.offloaded_data is not None:
        fitted["data"] = rendering.offloaded_data
    fitted["retrieval"] = retrieval
    if view is not None:
        view = view.model_copy(update={"text": None, "native_only": False})
        if not view.model_dump(exclude_defaults=True):
            view = None
    preview = rendering.preview or body
    return fit_observation_preview(fitted, preview, previously_omitted=0, max_bytes=tool_payload_max_bytes(view)), view
