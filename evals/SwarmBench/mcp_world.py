"""Expose the same five instance-bound upstream operations to Conversation."""

from contextlib import contextmanager
import json
import socket
from threading import Thread
from time import monotonic, sleep

import httpx
from mcp import types
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
import uvicorn

from personal_agent.kernel.config_models import MCPServerConfig, MCPToolConfig
from personal_agent.kernel.mcp_names import mcp_tool_name

SERVER = "swarmbench"
WRITE = "download_resource"
READS = {"search_global", "text_browser_view", "verify_download", "list_local_files"}


def local_name(name: str) -> str:
    return mcp_tool_name(SERVER, name)


class BatchDownloadMCP(FastMCP):
    def __init__(self, schemas, endpoint, *, docker_client=False):
        security = (
            TransportSecuritySettings(allowed_hosts=["host.docker.internal:*"])
            if docker_client
            else None
        )
        super().__init__(
            SERVER, stateless_http=True, json_response=True, transport_security=security
        )
        self.docker_client = docker_client
        self.endpoint = endpoint
        self.catalog = {
            s["name"]: types.Tool(
                name=s["name"],
                description=s["description"],
                inputSchema=s["parameters"],
            )
            for s in schemas
        }
        if self.catalog.keys() != READS | {WRITE}:
            raise ValueError("Unexpected upstream Batch Download tool catalog")

    async def list_tools(self):
        return list(self.catalog.values())

    async def call_tool(self, name, arguments):
        if name not in self.catalog:
            raise ValueError("Unknown Batch Download tool")
        headers = {}
        if self.docker_client:
            request = self.get_context().request_context.request
            headers["Authorization"] = request.headers.get("authorization", "")
        async with httpx.AsyncClient(timeout=90, trust_env=False) as client:
            response = await client.post(
                f"{self.endpoint}/{name}", json=arguments, headers=headers
            )
        result = response.raise_for_status().json()
        return types.CallToolResult(
            isError=not result["ok"],
            content=[
                types.TextContent(
                    type="text", text=json.dumps(result, ensure_ascii=False)
                )
            ],
        )


@contextmanager
def mcp_world(schemas, endpoint, *, docker_client=False):
    app = BatchDownloadMCP(schemas, endpoint, docker_client=docker_client)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(app.streamable_http_app(), log_level="warning")
        )
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 15
            while not server.started:
                if not thread.is_alive() or monotonic() >= deadline:
                    raise RuntimeError("SwarmBench MCP failed to start")
                sleep(0.05)
            yield MCPServerConfig(
                server_id=SERVER,
                endpoint=f"http://127.0.0.1:{port}/mcp",
                protocol_version="2025-03-26",
                timeout_seconds=90,
                tools=tuple(
                    MCPToolConfig(
                        remote_name=name,
                        timeout_seconds=90,
                        business_effect="write" if name == WRITE else "read",
                        side_effects=(
                            "write_local" if name == WRITE else "read_local",
                        ),
                        concurrency="exclusive" if name == WRITE else "parallel",
                        retry_safe=False,
                    )
                    for name in app.catalog
                ),
            )
        finally:
            server.should_exit = True
            thread.join()
