"""Prepare an isolated task workspace and start its advisory and Office tools."""

from __future__ import annotations

from contextlib import closing, contextmanager
import json
from pathlib import Path
import socket
import subprocess
import sys
from time import monotonic, sleep
from uuid import uuid4

import httpx

from evals.Toolathlon.confirmation_probe import mapping

from personal_agent.plugins.mcp.client.infra.rpc import MCPJsonRpcClient
from personal_agent.kernel.config_models import MCPServerConfig

from .agents import SERVER_ID
from .gateway import READS, tool_timeout_seconds


DB_IMAGE = "postgres:16-alpine"
CASE = "arxiv-survey-presentation"
PG = ("-e", "POSTGRES_USER=eigent", "-e", "POSTGRES_PASSWORD=camel", "-e", "POSTGRES_DB=toolathlon_gym")


def ready(action, *, seconds: float = 45) -> None:
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        if action():
            return
        sleep(0.25)
    raise TimeoutError("Task service did not become ready")


def mount(source: Path, target: str, *, readonly: bool = True) -> str:
    return f"type=bind,source={source},target={target}" + (",readonly" if readonly else "")


@contextmanager
def gateway(container_id: str, log_path: Path, services: Path):
    timeouts = {prefix: tool_timeout_seconds(definition)
                for prefix, definition in json.loads(services.read_bytes()).items()}
    with socket.socket() as listener:
        listener.bind(("0.0.0.0", 0))
        port = listener.getsockname()[1]
    token = uuid4().hex
    endpoint = f"http://127.0.0.1:{port}/mcp"
    with log_path.open("wb") as log:
        process = subprocess.Popen((sys.executable, "-u", str(Path(__file__).with_name("gateway.py")), container_id,
                                    str(port), token, str(services)), stdout=log, stderr=subprocess.STDOUT)
        try:
            def listening() -> bool:
                if process.poll() is not None:
                    raise RuntimeError(f"Task gateway exited, see {log_path}")
                try:
                    return httpx.get(endpoint, timeout=2).status_code == 401
                except httpx.TransportError:
                    return False

            ready(listening, seconds=180)
            base = MCPServerConfig(server_id=SERVER_ID, endpoint=endpoint, headers={"Authorization": f"Bearer {token}"},
                                   protocol_version="2025-03-26", timeout_seconds=max(timeouts.values()))
            with closing(MCPJsonRpcClient(base)) as client:
                catalog = [tool.raw for tool in client.list_tools()]
            tools = []
            for row in catalog:
                name = row["name"]
                timeout = timeouts[name.partition("__")[0]]
                if name in READS:
                    tools.append(mapping(name, "read", "read_local", business_effect="read", timeout_seconds=timeout))
                else:
                    tools.append(mapping(name, "update", "write_local", business_effect="write", timeout_seconds=timeout))
            config = MCPServerConfig.model_validate({**base.model_dump(), "tools": tools})
            yield config, catalog
        finally:
            process.terminate()
            process.wait(timeout=15)
