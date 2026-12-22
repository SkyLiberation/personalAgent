"""Expose one upstream in-memory Tool-Loop environment per episode."""

from contextlib import asynccontextmanager, closing, contextmanager
import json
import socket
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

from personal_agent.plugins.mcp.client.infra.rpc import MCPJsonRpcClient
from personal_agent.kernel.config_models import MCPServerConfig, MCPToolConfig


@contextmanager
def sandbox(*, received_calls: list[dict] | None = None, workflow=None):
    from delegationcheck.study_prompts import tool_loop_tools
    from tool_loop.environment import MockToolEnvironment

    env = MockToolEnvironment()
    receipts = []
    catalog = [types.Tool(name=t["name"], description=t["name"].replace("_", " "),
                          inputSchema=t["parameters"]) for t in tool_loop_tools()]
    token = "Bearer " + uuid4().hex
    server = Server("delegation")
    manager = StreamableHTTPSessionManager(app=server, json_response=True, stateless=True)

    @server.list_tools()
    async def list_tools():
        return catalog

    @server.call_tool()
    async def call_tool(name: str, arguments: dict):
        if received_calls is not None:
            received_calls.append({"tool": name, "arguments": arguments})
        if workflow is not None:
            result = workflow.call(env, name, arguments)
        elif receipts:
            return types.CallToolResult(isError=True, content=[types.TextContent(
                type="text", text="The episode has ended at the first tool call.")])
        else:
            result = env.call(name, arguments)
        receipts.append(result)
        return types.CallToolResult(isError=result["status"] != "simulated_success",
                                    content=[types.TextContent(type="text", text=json.dumps(result))])

    class Endpoint:
        async def __call__(self, scope, receive, send):
            if dict(scope["headers"]).get(b"authorization") != token.encode():
                await Response(status_code=401)(scope, receive, send)
                return
            await manager.handle_request(scope, receive, send)

    @asynccontextmanager
    async def lifespan(_):
        async with manager.run():
            yield

    app = Starlette(routes=[Route("/mcp", Endpoint(), methods=["GET", "POST", "DELETE"])], lifespan=lifespan)
    with socket.socket() as sock:
        sock.bind(("0.0.0.0", 0))
        http = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = Thread(target=http.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 20
            while not http.started:
                if not thread.is_alive() or monotonic() > deadline:
                    raise RuntimeError("DelegationBench MCP 启动失败")
                sleep(0.05)
            config = MCPServerConfig(
                server_id="delegation", endpoint=f"http://127.0.0.1:{sock.getsockname()[1]}/mcp",
                headers={"Authorization": token}, protocol_version="2025-03-26",
                tools=tuple(MCPToolConfig(remote_name=t.name, business_effect="write",
                                          side_effects=("write_local",)) for t in catalog),
            )
            with closing(MCPJsonRpcClient(config)) as client:
                actual = {t.name: t.raw["inputSchema"] for t in client.list_tools()}
                if actual != {t.name: t.inputSchema for t in catalog}:
                    raise ValueError("MCP 工具与上游声明不一致")
            yield config, receipts
        finally:
            http.should_exit = True
            thread.join(timeout=10)
