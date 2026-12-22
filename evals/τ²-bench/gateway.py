"""Expose only the upstream agent toolkit to the two real runtimes."""

import asyncio
from contextlib import asynccontextmanager, closing, contextmanager
import socket
import re
from threading import Thread
from time import monotonic, sleep
from uuid import uuid4

import uvicorn
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Route
from tau2.environment.toolkit import ToolType
from tau2.domains.telecom.utils import TELECOM_TECH_SUPPORT_POLICY_MANUAL_PATH

from personal_agent.plugins.mcp.client.infra.rpc import MCPJsonRpcClient, MCPToolReportedError
from personal_agent.kernel.config_models import MCPServerConfig, MCPToolConfig

from .bridge import SessionAgent


MANUAL = "read_tech_support_manual"


def application(catalog: dict[str, types.Tool], sections: dict[str, str], agent: SessionAgent, credential: str):
    server = Server("telecom")
    manager = StreamableHTTPSessionManager(app=server, json_response=True, stateless=True)

    @server.list_tools()
    async def list_tools():
        return list(catalog.values())

    @server.call_tool()
    async def call_tool(name: str, arguments: dict):
        if name not in catalog:
            raise ValueError("Unknown telecom agent tool")
        if name == MANUAL:
            return [types.TextContent(type="text", text=sections[arguments["section"]])]
        receipt = await asyncio.to_thread(agent.call, name, arguments)
        return types.CallToolResult(isError=receipt.error, content=[
            types.TextContent(type="text", text=receipt.content or ""),
        ])

    class Endpoint:
        async def __call__(self, scope, receive, send):
            if dict(scope["headers"]).get(b"authorization") != credential.encode():
                await Response(status_code=401)(scope, receive, send)
                return
            await manager.handle_request(scope, receive, send)

    @asynccontextmanager
    async def lifespan(_):
        async with manager.run():
            yield

    return Starlette(routes=[Route("/mcp", Endpoint(), methods=["GET", "POST", "DELETE"])], lifespan=lifespan)


@contextmanager
def serve(environment, agent: SessionAgent):
    catalog = {}
    mappings = []
    for tool in environment.get_tools():
        function = tool.openai_schema["function"]
        catalog[tool.name] = types.Tool(name=tool.name, description=function["description"],
                                        inputSchema=function["parameters"])
        read = environment.tools.tool_type(tool.name) == ToolType.READ
        mappings.append(MCPToolConfig(remote_name=tool.name, business_effect="read" if read else "may_write",
                                      side_effects=("read_local" if read else "write_local",), timeout_seconds=90))
    manual = TELECOM_TECH_SUPPORT_POLICY_MANUAL_PATH.read_text(encoding="utf-8")
    sections = {part.splitlines()[0][2:]: part for part in re.split(r"(?m)(?=^# )", manual) if part}
    if "".join(sections.values()) != manual:
        raise ValueError("Manual sections must reproduce the complete upstream text")
    catalog[MANUAL] = types.Tool(name=MANUAL, description="Read a section of the official telecom technical support manual.",
                                inputSchema={"type": "object", "properties": {"section": {
                                    "type": "string", "enum": list(sections)}}, "required": ["section"]})
    mappings.append(MCPToolConfig(remote_name=MANUAL, business_effect="read", side_effects=("read_local",)))
    credential = "Bearer " + uuid4().hex
    with socket.socket() as sock:
        sock.bind(("0.0.0.0", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(application(catalog, sections, agent, credential), log_level="warning"))
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 20
            while not server.started:
                if not thread.is_alive() or monotonic() >= deadline:
                    raise RuntimeError("Telecom MCP did not start")
                sleep(0.05)
            config = MCPServerConfig(server_id="telecom", endpoint=f"http://127.0.0.1:{port}/mcp",
                                     headers={"Authorization": credential}, protocol_version="2025-03-26",
                                     tools=tuple(mappings), timeout_seconds=90)
            with closing(MCPJsonRpcClient(config)) as client:
                actual = {t.raw["name"]: t.raw for t in client.list_tools()}
                if (actual.keys() != catalog.keys() or any(actual[name]["inputSchema"] != tool.inputSchema
                        or actual[name]["description"] != tool.description for name, tool in catalog.items())):
                    raise ValueError("MCP catalog differs from the upstream agent toolkit")
                for heading, part in sections.items():
                    read = client.call_tool(MANUAL, {"section": heading})
                    if read["content"][0]["text"] != part:
                        raise ValueError("MCP changed the official manual")
                try:
                    client.call_tool("read_evaluation_criteria", {})
                except MCPToolReportedError:
                    pass
                else:
                    raise ValueError("Unknown scoring tool was accessible")
            yield config
        finally:
            agent.close()
            server.should_exit = True
            thread.join(timeout=10)
