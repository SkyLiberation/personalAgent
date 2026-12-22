"""Expose the same task-scoped Toolathlon-Gym tools to both runners."""

from __future__ import annotations

import argparse
import json
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import timedelta
from pathlib import Path

import uvicorn
from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.applications import Starlette
from starlette.routing import Route


WORKSPACE = "/workspace/shared"
DEFAULT_TOOL_TIMEOUT_SECONDS = 90
PLAYWRIGHT_TOOLS = (
    "browser_navigate", "browser_snapshot", "browser_snapshot_search",
    "browser_snapshot_navigate_to_span", "browser_snapshot_navigate_to_line",
    "browser_snapshot_navigate_to_first_span", "browser_snapshot_navigate_to_last_span",
    "browser_snapshot_navigate_to_prev_span", "browser_snapshot_navigate_to_next_span",
)

READS = {
    "arxiv__search_papers", "arxiv-latex__list_paper_sections", "arxiv-latex__get_paper_section",
    "arxiv-latex__get_paper_prompt",
    *(f"playwright_with_chunk__{name}" for name in PLAYWRIGHT_TOOLS),
    "filesystem__read_file", "filesystem__list_directory", "excel__get_workbook_metadata",
    "excel__read_data_from_excel", "pptx__get_presentation_info", "pptx__extract_presentation_text",
}


def tool_timeout_seconds(definition: dict) -> int:
    return definition.get("client_session_timeout_seconds", DEFAULT_TOOL_TIMEOUT_SECONDS)


def app(container: str, token: str, services: dict) -> Starlette:
    server = Server("ms-eval")
    clients: dict[str, tuple[ClientSession, str]] = {}
    tools: list[types.Tool] = []
    manager = StreamableHTTPSessionManager(app=server, json_response=True, stateless=True)

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return tools

    @server.call_tool()
    async def call_tool(name: str, arguments: dict) -> types.CallToolResult:
        prefix = name.partition("__")[0]
        client, upstream_name = clients[name]
        if prefix == "fetch" or (prefix == "playwright_with_chunk" and upstream_name == "browser_navigate"):
            origin = "http://localhost:" + services[prefix]["port"]
            url = arguments.get("url")
            if not isinstance(url, str) or not (url == origin or url.startswith(origin + "/")):
                return denied("Only the task-local site is available.")
        # Mixed tasks share one HTTP endpoint, but only the browser gets its longer deadline.
        if "playwright_with_chunk" in services and prefix != "playwright_with_chunk":
            return await client.call_tool(upstream_name, arguments,
                                          read_timeout_seconds=timedelta(seconds=DEFAULT_TOOL_TIMEOUT_SECONDS))
        return await client.call_tool(upstream_name, arguments)

    @asynccontextmanager
    async def lifespan(_app):
        async with AsyncExitStack() as stack:
            for prefix, definition in services.items():
                options = [arg for k, v in definition.get("env", {}).items() for arg in ("-e", f"{k}={v}")]
                if "cwd" in definition:
                    options.extend(["--workdir", definition["cwd"]])
                target = definition["container"] if prefix == "terminal" else container
                params = StdioServerParameters(command="docker", args=["exec", "-i", *options, target, *definition["command"]])
                read, write = await stack.enter_async_context(stdio_client(params))
                seconds = definition.get("client_session_timeout_seconds")
                timeout = timedelta(seconds=seconds) if seconds is not None else None
                client = await stack.enter_async_context(ClientSession(read, write, read_timeout_seconds=timeout))
                await client.initialize()
                catalog = {tool.name: tool for tool in (await client.list_tools()).tools}
                expected = definition.get("expected", sorted(catalog))
                if not expected:
                    raise ValueError(f"Empty tool inventory for {prefix}")
                if missing := set(expected) - catalog.keys():
                    raise ValueError(f"{prefix} is missing official tools: {sorted(missing)}")
                for upstream_name in expected:
                    name = f"{prefix}__{upstream_name}"
                    clients[name] = client, upstream_name
                    tools.append(catalog[upstream_name].model_copy(update={"name": name}))
            async with manager.run():
                yield

    async def mcp(scope, receive, send):
        if dict(scope["headers"]).get(b"authorization") != f"Bearer {token}".encode():
            await send({"type": "http.response.start", "status": 401, "headers": []})
            await send({"type": "http.response.body", "body": b""})
            return
        await manager.handle_request(scope, receive, send)

    class Endpoint:
        async def __call__(self, scope, receive, send):
            await mcp(scope, receive, send)

    return Starlette(routes=[Route("/mcp", Endpoint(), methods=["GET", "POST", "DELETE"])], lifespan=lifespan)


def denied(reason: str) -> types.CallToolResult:
    return types.CallToolResult(isError=True, content=[types.TextContent(type="text", text=reason)])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("container")
    parser.add_argument("port", type=int)
    parser.add_argument("token")
    parser.add_argument("services", type=Path)
    args = parser.parse_args()
    services = json.loads(args.services.read_bytes())
    uvicorn.run(app(args.container, args.token, services), host="0.0.0.0", port=args.port)
