"""Expose the same task-scoped Toolathlon-Gym tools to both runners."""

from __future__ import annotations

import argparse
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

import uvicorn
from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.applications import Starlette
from starlette.routing import Route


ORIGINALS = ("presentation_style.txt", "survey_outline.md")
WORKSPACE = "/task/workspace"
GUIDES = {"http://localhost:30231", "http://localhost:30231/", "http://localhost:30231/guide.html"}
READS = {
    "arxiv_search_papers", "latex_list_paper_sections", "latex_get_paper_section", "latex_get_paper_prompt",
    "browser_browser_navigate", "workspace_read_file", "excel_get_workbook_metadata",
    "excel_read_data_from_excel", "pptx_get_presentation_info", "pptx_extract_presentation_text",
}


def backends() -> dict[str, tuple[tuple[str, ...], tuple[str, ...]]]:
    return {
        "arxiv": (("arxiv-mcp-server", "--storage-path", "/tmp/arxiv"), ("search_papers",)),
        "latex": (("python", "/opt/ms/arxiv-latex-mcp/server/main.py"), (
            "list_paper_sections", "get_paper_section", "get_paper_prompt",
        )),
        "browser": (("node", "/opt/ms/playwright-mcp/cli.js", "--headless", "--isolated", "--no-sandbox",
                     "--executable-path", "/root/.cache/ms-playwright/chromium-1182/chrome-linux/chrome",
                     "--image-responses", "omit", "--allowed-origins", "localhost:30231"),
                    ("browser_navigate",)),
        "excel": (("excel-mcp-server", "stdio"), (
            "create_workbook", "create_worksheet", "rename_worksheet", "delete_worksheet", "write_data_to_excel",
            "format_range", "get_workbook_metadata", "read_data_from_excel",
        )),
        "pptx": (("ppt_mcp_server",), (
            "create_presentation", "add_slide", "populate_placeholder", "manage_text", "save_presentation",
            "get_presentation_info", "extract_presentation_text",
        )),
    }


def app(container: str, workspace: Path, token: str) -> Starlette:
    server = Server("ms-eval")
    clients: dict[str, tuple[ClientSession, str]] = {}
    tools: list[types.Tool] = []
    manager = StreamableHTTPSessionManager(app=server, json_response=True, stateless=True)

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return tools

    @server.call_tool()
    async def call_tool(name: str, arguments: dict) -> types.CallToolResult:
        if name == "workspace_read_file":
            return types.CallToolResult(content=[types.TextContent(
                type="text", text=(workspace / arguments["name"]).read_text(encoding="utf-8"),
            )])
        if name == "browser_browser_navigate" and arguments["url"] not in GUIDES:
            return denied("Only the two mock survey guide pages are available in this task.")
        for key in ("filepath", "file_path", "save_path", "path", "image_path", "template_path"):
            if value := arguments.get(key):
                filename = Path(value).name
                if filename in {"", ".", ".."} or value not in {filename, f"{WORKSPACE}/{filename}"} or "\\" in value:
                    return denied("Use a filename in the task workspace.")
                arguments[key] = f"{WORKSPACE}/{filename}"
        client, upstream_name = clients[name]
        return await client.call_tool(upstream_name, arguments)

    @asynccontextmanager
    async def lifespan(_app):
        async with AsyncExitStack() as stack:
            for prefix, (command, expected) in backends().items():
                params = StdioServerParameters(command="docker", args=["exec", "-i", container, *command])
                read, write = await stack.enter_async_context(stdio_client(params))
                client = await stack.enter_async_context(ClientSession(read, write))
                await client.initialize()
                catalog = {tool.name: tool for tool in (await client.list_tools()).tools}
                if missing := set(expected) - catalog.keys():
                    raise ValueError(f"{prefix} is missing official tools: {sorted(missing)}")
                for upstream_name in expected:
                    name = f"{prefix}_{upstream_name}"
                    clients[name] = client, upstream_name
                    tools.append(catalog[upstream_name].model_copy(update={"name": name}))
            tools.append(types.Tool(
                name="workspace_read_file", description=f"Read an original document in {WORKSPACE}.",
                inputSchema={"type": "object", "properties": {"name": {"type": "string", "enum": list(ORIGINALS)}},
                             "required": ["name"]},
            ))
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
    parser.add_argument("workspace", type=Path)
    parser.add_argument("port", type=int)
    parser.add_argument("token")
    args = parser.parse_args()
    uvicorn.run(app(args.container, args.workspace, args.token), host="0.0.0.0", port=args.port)
