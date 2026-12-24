"""Commit a tool's result presentation within the Conversation receipt budget."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import JsonValue

from personal_agent.application.conversation.observation_bounds import (
    MAX_TOOL_OBSERVATION_BYTES,
    fit_observation_preview,
    select_offload_text,
    serialized_length,
    serialized_utf8_size,
    tool_payload_max_bytes,
)
from personal_agent.kernel.contracts.tool import ToolArtifact
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool_result import (
    ToolResultContract,
    ToolResultRendering,
    ToolResultView,
)


@dataclass(frozen=True, slots=True)
class StoredOutput:
    resource: ResourceRef
    total_lines: int


@dataclass(frozen=True, slots=True)
class SpillPolicy:
    store: Callable[[ExecutionScope, str, str], StoredOutput]


class ToolResults:
    def __init__(self, policies: list[SpillPolicy]) -> None:
        if len(policies) > 1:
            raise ValueError("同一预设只能安装一个工具原文保存策略")
        self._spill = policies[0] if policies else None

    def retain_dispatch(self, scope: ExecutionScope, name: str, output: ToolArtifact) -> ResourceRef | None:
        """Keep the exact JSON for audit without modifying what the program receives."""
        if self._spill is None or not output.ok:
            return None
        try:
            body = json.dumps(output.data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            if len(body.encode("utf-8")) > MAX_TOOL_OBSERVATION_BYTES:
                return self._spill.store(scope, name, body).resource
        except Exception:
            logging.getLogger(__name__).warning("Cannot retain dispatch %s for %s", scope.task_id, name)
        return None

    def prepare(
        self,
        payload: dict[str, Any],
        *,
        contract: ToolResultContract[Any],
        execution_scope: ExecutionScope, capability_id: str,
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
                    inline_data=fallback_data if fallback_data is not None else {},
                    offloaded_data=fallback_data,
                    view=ToolResultView(presentation_error=f"Tool result presentation failed ({type(error).__name__})."),
                )

        view = rendering.view
        if view is not None and text_prefix:
            view = view.model_copy(update={"leading_text": text_prefix})
        inline = payload if rendering.inline_data is None else {**payload, "data": rendering.inline_data}
        if rendering.uses_stream_limits:
            return inline, view
        # A projected text receipt has one body, independent of the size of the protocol envelope.
        text_receipt = view is not None and view.data_as_text
        original = inline if text_receipt or (view and view.presentation_error) else payload
        original_bytes = serialized_utf8_size(original)
        if original_bytes <= MAX_TOOL_OBSERVATION_BYTES and serialized_utf8_size(inline) <= tool_payload_max_bytes(view):
            return inline, view

        body = rendering.offload_body if rendering.offload_body is not None else select_offload_text(original)
        retrieval: dict[str, JsonValue] = {
            "original_bytes": original_bytes,
            "original_chars": serialized_length(original),
        }
        if self._spill is None:
            retrieval["unavailable_reason"] = "未启用工具原文保存，无法重新读取省略内容。"
        else:
            try:
                stored = self._spill.store(execution_scope, capability_id, body)
            except Exception as error:
                retrieval["unavailable_reason"] = (
                    f"Offload failed ({type(error).__name__}); the omitted part cannot be re-read in this turn."
                )
            else:
                retrieval["resource_ref"] = stored.resource.model_dump(mode="json")
                retrieval["total_lines"] = stored.total_lines

        fitted = {key: value for key, value in payload.items()
                  if key in {"ok", "error", "error_kind", "status"}}
        if payload.get("dispatch_settled") is False:
            fitted["dispatch_settled"] = False
        if rendering.offloaded_data is not None:
            fitted["data"] = rendering.offloaded_data
        fitted["retrieval"] = retrieval
        if view is not None:
            view = view.model_copy(update={"text": None, "native_only": False, "data_as_text": False})
            if not view.model_dump(exclude_defaults=True):
                view = None
        preview = rendering.preview or body
        return fit_observation_preview(fitted, preview, previously_omitted=0, max_bytes=tool_payload_max_bytes(view)), view
