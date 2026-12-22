"""MCP wire validation and ordered projection into a single tool message."""

import base64
import binascii
import json
from typing import Any, Literal

from jsonschema.exceptions import ValidationError
from jsonschema.protocols import Validator
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from personal_agent.kernel.contracts.tool_result import (
    ToolResultContract,
    ToolResultRendering,
    ToolResultView,
)

from .infra.rpc import MCPError


class MCPToolOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: Literal["mcp"] = "mcp"
    server_id: str = Field(min_length=1)
    remote_name: str = Field(min_length=1)
    content: list[dict[str, JsonValue]]
    structured_content: dict[str, JsonValue] | None
    metadata: dict[str, JsonValue]


def validated_output(
    server_id: str,
    remote_name: str,
    result: dict[str, Any],
    remote_validator: Validator | None,
    local_validator: Validator | None,
) -> MCPToolOutput:
    content = result.get("content")
    if not isinstance(content, list) or not all(_valid_content_block(block) for block in content):
        raise MCPError("MCP tool returned invalid content blocks.")
    structured = result.get("structuredContent")
    if structured is not None and not isinstance(structured, dict):
        raise MCPError("MCP tool returned non-object structuredContent.")
    for validator in (remote_validator, local_validator):
        if validator is not None:
            if not isinstance(structured, dict):
                raise MCPError("MCP tool did not return its required structuredContent.")
            try:
                validator.validate(structured)
            except ValidationError:
                raise MCPError("MCP tool result violates its declared output Schema.") from None
    if local_validator is not None and len(content) == 1 and content[0]["type"] == "text":
        try:
            serialized = json.loads(content[0]["text"])
        except ValueError:
            serialized = None
        if isinstance(serialized, (dict, list)) and serialized != structured:
            raise MCPError("MCP tool structuredContent conflicts with its JSON text content.")
    return MCPToolOutput(
        server_id=server_id,
        remote_name=remote_name,
        content=content,
        structured_content=structured,
        metadata={key: value for key, value in result.items() if key not in {"content", "structuredContent"}},
    )


def _valid_content_block(block: Any) -> bool:
    if not isinstance(block, dict):
        return False
    kind = block.get("type")
    if not isinstance(kind, str):
        return False
    if kind == "text":
        return isinstance(block.get("text"), str)
    if kind in {"image", "audio"}:
        return isinstance(block.get("mimeType"), str) and _valid_base64(block.get("data"))
    if kind == "resource_link":
        return _has_resource_uri(block) and isinstance(block.get("name"), str)
    if kind == "resource":
        resource = block.get("resource")
        if not isinstance(resource, dict) or not _has_resource_uri(resource):
            return False
        if "text" in resource:
            return isinstance(resource["text"], str) and "blob" not in resource
        return _valid_base64(resource.get("blob"))
    return False


def _has_resource_uri(resource: dict[str, Any]) -> bool:
    return isinstance(resource.get("uri"), str) and bool(resource["uri"])


def _valid_base64(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        return False
    return True


def _block_text(block: dict[str, Any]) -> str:
    kind = block["type"]
    if kind == "text":
        return block["text"]
    if kind == "resource_link":
        return f'{block["name"]} ({block["uri"]})'
    if kind == "resource":
        resource = block["resource"]
        if "text" in resource:
            return f'{resource["uri"]}\n{resource["text"]}'
        return f'[{resource["uri"]}，已省略二进制内容]'
    return f'[{kind}，{block["mimeType"]}，已省略二进制内容]'


def _render_mcp(output: MCPToolOutput) -> ToolResultRendering:
    body = "\n".join(_block_text(block) for block in output.content)
    if not body.strip():
        if output.structured_content is not None:
            body = json.dumps(output.structured_content, ensure_ascii=False, separators=(",", ":"))
        else:
            body = "工具未返回可展示的内容。"
    return ToolResultRendering(
        inline_data=body, offload_body=body, view=ToolResultView(data_as_text=True),
    )


MCP_RESULT_CONTRACT = ToolResultContract(MCPToolOutput.model_validate, _render_mcp, definition_ref="mcp-result.v2")
