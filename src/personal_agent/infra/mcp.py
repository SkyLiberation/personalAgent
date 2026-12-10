"""MCP protocol and tool discovery for one negotiated transport generation."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from personal_agent.infra.mcp_transport import HTTPTransport, MCPError, StdioTransport, WireMessage
from personal_agent.kernel.config_models import MCPServerConfig

_MAX_TOOL_LIST_PAGES = 64
_MAX_TOOL_ERROR_CHARS = 2048
_SUPPORTED_PROTOCOLS = frozenset({"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"})


@dataclass(frozen=True, slots=True)
class MCPToolDefinition:
    name: str
    description: str
    input_schema: Any
    output_schema: Any
    declares_output_schema: bool
    raw: dict[str, Any]


class MCPToolReportedError(MCPError):
    """A valid tools/call response explicitly marked as an error by the server."""

    @classmethod
    def from_content(cls, content: object) -> MCPToolReportedError:
        if isinstance(content, list):
            texts = (block["text"] for block in content if isinstance(block, dict)
                     and block.get("type") == "text" and isinstance(block.get("text"), str))
            detail = "\n".join(texts).strip()
            if detail:
                return cls(detail[:_MAX_TOOL_ERROR_CHARS])
        return cls("MCP server reported a tool error.")


class MCPJsonRpcClient:
    """One session. A lost or closed transport is replaced by its owner."""

    def __init__(
        self,
        config: MCPServerConfig,
        *,
        on_list_changed: Callable[[], None] | None = None,
        on_failure: Callable[[MCPError], None] | None = None,
    ) -> None:
        self.config = config
        self._on_list_changed = on_list_changed
        self._on_failure = on_failure
        self._lock = threading.Lock()
        self._initialize_lock = threading.Lock()
        self._next_id = 1
        self._initialized = False
        self._closed = False
        self.accepts_list_changes = False
        self._transport = (StdioTransport if config.transport == "stdio" else HTTPTransport)(
            config, self._notification, self._failure,
        )

    @property
    def server_id(self) -> str:
        return self.config.server_id

    @property
    def event_stream_ready(self) -> bool:
        return isinstance(self._transport, HTTPTransport) and self._transport.event_stream_ready

    def initialize(self) -> None:
        with self._initialize_lock:
            if self._closed:
                raise MCPError("MCP session is closed.", kind="disconnected", not_sent=True)
            if self._initialized:
                return
            if self.config.protocol_version not in _SUPPORTED_PROTOCOLS:
                raise MCPError("MCP configuration specifies an unsupported protocol version.", kind="configuration")
            self._transport.start()
            result = self._request("initialize", {
                "protocolVersion": self.config.protocol_version,
                "capabilities": {},
                "clientInfo": {"name": "personal-agent", "version": "0.1.0"},
            })
            version = result.get("protocolVersion")
            info = result.get("serverInfo")
            capabilities = result.get("capabilities")
            tool_capability = capabilities.get("tools") if isinstance(capabilities, dict) else None
            if not isinstance(version, str) or version not in _SUPPORTED_PROTOCOLS:
                raise MCPError("MCP server returned an unsupported protocol version.")
            if not isinstance(info, dict) or not all(isinstance(info.get(key), str) and info[key] for key in ("name", "version")):
                raise MCPError("MCP server returned an invalid serverInfo.")
            if not isinstance(tool_capability, dict):
                raise MCPError("MCP server does not advertise the tools capability.")
            self.accepts_list_changes = tool_capability.get("listChanged", False)
            if type(self.accepts_list_changes) is not bool:
                raise MCPError("MCP server returned an invalid tools.listChanged capability.")
            if isinstance(self._transport, HTTPTransport):
                self._transport.protocol_version = version
            self._request("notifications/initialized", {}, notification=True)
            self._initialized = True
            if self.accepts_list_changes and isinstance(self._transport, HTTPTransport):
                self._transport.start_events()

    def list_tools(self) -> tuple[MCPToolDefinition, ...]:
        self.initialize()
        definitions: list[MCPToolDefinition] = []
        names: set[str] = set()
        cursors: set[str] = set()
        params: dict[str, str] = {}
        deadline = time.monotonic() + self.config.timeout_seconds
        for _ in range(_MAX_TOOL_LIST_PAGES):
            result = self._request("tools/list", params, timeout=deadline - time.monotonic())
            page = result.get("tools")
            if not isinstance(page, list):
                raise MCPError("MCP server returned an invalid tools/list payload.")
            for item in page:
                definition = self._tool_definition(item)
                if definition.name in names:
                    raise MCPError("MCP server returned duplicate tool definitions.")
                names.add(definition.name)
                definitions.append(definition)
            if "nextCursor" not in result:
                return tuple(definitions)
            cursor = result["nextCursor"]
            if not isinstance(cursor, str):
                raise MCPError("MCP server returned an invalid tools/list nextCursor.")
            if cursor in cursors:
                raise MCPError("MCP server returned a repeated tools/list cursor.")
            cursors.add(cursor)
            params = {"cursor": cursor}
        raise MCPError(f"MCP server exceeded {_MAX_TOOL_LIST_PAGES} tools/list pages.")

    def _tool_definition(self, item: Any) -> MCPToolDefinition:
        name = item.get("name") if isinstance(item, dict) else None
        if not isinstance(name, str) or not name or name != name.strip():
            raise MCPError("MCP server returned an invalid remote tool name.")
        description = item.get("description", name)
        if not isinstance(description, str):
            raise MCPError("MCP server returned an invalid remote tool description.")
        if self._contains_secret(item):
            raise MCPError("MCP tool discovery returned credential material.")
        return MCPToolDefinition(
            name, description or name, item.get("inputSchema"), item.get("outputSchema"), "outputSchema" in item, item,
        )

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.initialize()
        result = self._request("tools/call", {"name": name, "arguments": arguments})
        if self._contains_secret(result):
            raise MCPError("MCP tool result contained credential material.")
        is_error = result.get("isError", False)
        if type(is_error) is not bool:
            raise MCPError("MCP tool result has an invalid isError value.")
        if is_error:
            raise MCPToolReportedError.from_content(result.get("content"))
        return result

    def _contains_secret(self, payload: Any) -> bool:
        secrets = tuple(value for value in self._transport.secrets if value)

        if not secrets:
            return False
        remaining = [payload]
        while remaining:
            value = remaining.pop()
            if isinstance(value, str):
                if any(secret == value or len(secret) >= 6 and secret in value for secret in secrets):
                    return True
            elif isinstance(value, dict):
                remaining.extend(value)
                remaining.extend(value.values())
            elif isinstance(value, list):
                remaining.extend(value)
        return False

    def _notification(self, message: WireMessage) -> None:
        if (
            self.accepts_list_changes and self._on_list_changed is not None
            and "id" not in message and message.get("method") == "notifications/tools/list_changed"
        ):
            self._on_list_changed()

    def _failure(self, error: MCPError) -> None:
        if self._on_failure is not None:
            self._on_failure(error)

    def _request(
        self, method: str, params: dict[str, Any], *, notification: bool = False, timeout: float | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self._closed:
                raise MCPError("MCP session is closed.", kind="disconnected", not_sent=True)
            request_id = self._next_id
            self._next_id += 1
        timeout = self.config.timeout_seconds if timeout is None else timeout
        if timeout <= 0:
            raise MCPError("MCP request deadline elapsed before sending.", kind="timeout", not_sent=True)
        payload: WireMessage = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notification:
            payload["id"] = request_id
        try:
            response = self._transport.request(payload, timeout)
        except MCPError as error:
            if method == "tools/call" and error.kind in {"disconnected", "authorization"}:
                self._failure(error)
            raise
        if notification:
            return {}
        if type(response.get("id")) is not int or response["id"] != request_id:
            raise MCPError("MCP response ID does not match its request.")
        if "error" in response:
            error = response["error"]
            if (
                "result" in response or not isinstance(error, dict)
                or type(error.get("code")) is not int or not isinstance(error.get("message"), str)
            ):
                raise MCPError("MCP returned a malformed JSON-RPC error.")
            raise MCPError(f"MCP JSON-RPC error {error['code']} for {method}.", kind="rpc")
        result = response.get("result")
        if not isinstance(result, dict):
            raise MCPError(f"MCP server returned an invalid result for {method}.")
        return result

    def close(self) -> bool:
        with self._lock:
            self._closed = True
        return self._transport.close()


__all__ = ["MCPError", "MCPJsonRpcClient", "MCPToolDefinition", "MCPToolReportedError"]
