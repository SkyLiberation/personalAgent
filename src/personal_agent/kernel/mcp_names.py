"""Stable model and local names for deployment-approved MCP operations."""

import hashlib
import json
import re


def mcp_tool_name(server_id: str, remote_name: str) -> str:
    def segment(value: str) -> str:
        return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_") or "tool"

    name = f"mcp__{segment(server_id)}__{segment(remote_name)}"
    if len(name) <= 64:
        return name
    original = json.dumps((server_id, remote_name), ensure_ascii=False).encode("utf-8")
    suffix = hashlib.sha256(original).hexdigest()[:16]
    return f"{name[:46]}__{suffix}"


def mcp_loader_name(server_id: str) -> str:
    return mcp_tool_name(server_id, "load_tools")
