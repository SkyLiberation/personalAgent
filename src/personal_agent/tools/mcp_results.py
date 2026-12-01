"""MCP result validation and model-facing projection."""

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from personal_agent.kernel.contracts.tool_result import ToolResultContract, ToolResultRendering


class MCPToolOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: Literal["mcp"]
    server_id: str = Field(min_length=1)
    remote_name: str = Field(min_length=1)
    text: str | None
    structured_content: dict[str, JsonValue] | None
    content: list[dict[str, JsonValue]]
    raw: dict[str, JsonValue]


def _json(value: JsonValue) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)


def _content_covers_structured_result(
    content: list[dict[str, JsonValue]], structured: dict[str, JsonValue],
) -> bool:
    if not content:
        return False
    values = []
    try:
        for block in content:
            text = block.get("text")
            if block.get("type") != "text" or not isinstance(text, str):
                return False
            values.append(json.loads(text))
        represented = {_json(values)}
        if len(values) == 1:
            represented.add(_json(values[0]))
        # FastMCP can wrap a typed result while rendering its value directly.
        return _json(structured) in represented or (
            structured.keys() == {"result"} and _json(structured["result"]) in represented
        )
    except (ValueError, RecursionError):
        return False


def _render_mcp(output: MCPToolOutput) -> ToolResultRendering:
    data = output.model_dump(mode="json")
    raw = {**output.raw}
    for key, normalized in (("content", output.content), ("structuredContent", output.structured_content)):
        if key in raw and _json(raw[key]) == _json(normalized):
            del raw[key]
    if raw or not output.raw:
        data["raw"] = raw
    else:
        del data["raw"]

    text = "\n".join(block["text"] for block in output.content
                     if block.get("type") == "text" and isinstance(block.get("text"), str))
    if output.text == (text or None):
        del data["text"]
    if output.structured_content is not None and _content_covers_structured_result(
        output.content, output.structured_content,
    ):
        del data["structured_content"]

    only_text = (text and all(block.keys() == {"type", "text"} for block in output.content)
                 and not raw and data.get("structured_content") is None and "text" not in data)
    original = text if only_text else json.dumps(data, ensure_ascii=False, indent=2)
    return ToolResultRendering(inline_data=data, offload_body=original, preview=output.text)


MCP_RESULT_CONTRACT = ToolResultContract(MCPToolOutput.model_validate, _render_mcp, definition_ref="mcp-result.v1")
