from __future__ import annotations

import asyncio
import logging
import os
import socket
import sys
import webbrowser

import uvicorn

from personal_agent.adapters.web.api import create_app, frontend_dist_dir
from personal_agent.adapters.web.browser_sessions import BrowserSessions
from personal_agent.adapters.web.request_trust import WebOrigin
from personal_agent.kernel.config import Settings
from personal_agent.kernel.config_models import DEFAULT_WEB_ORIGINS

_BIND_HOST = "127.0.0.1"


def launch_web(*, port: int, no_open: bool) -> None:
    dist = frontend_dist_dir()
    if not (dist / "index.html").is_file() or not (dist / "assets").is_dir():
        raise ValueError(f"缺少前端构建产物 {dist}。请先在 frontend 中执行 npm run build。")

    settings = Settings.from_env()
    local = f"http://{_BIND_HOST}:{port}"
    if settings.web.origins == DEFAULT_WEB_ORIGINS and port != 8000:
        settings.web.origins = (local, f"http://localhost:{port}")
    origins = tuple((value, WebOrigin.parse(value)) for value in settings.web.origins)
    local_entry = next((
        (value, origin) for value, origin in origins
        if origin.scheme == "http" and origin.port == port and origin.host in {_BIND_HOST, "localhost"}
    ), None)
    entry = local_entry or next(((value, origin) for value, origin in origins if origin.secure), None)
    if entry is None:
        raise ValueError(f"Web 来源未配置监听地址 {local} 或 HTTPS 访问地址。")
    advertised, origin = entry

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if os.name == "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((_BIND_HOST, port))
        except OSError as exc:
            raise OSError(f"无法监听 {_BIND_HOST}:{port}。{exc}") from exc

        app = create_app(settings)
        server = uvicorn.Server(uvicorn.Config(
            app, host=_BIND_HOST, port=port, access_log=False,
            log_level=logging.getLevelNamesMapping().get(settings.log_level.upper(), logging.INFO),
        ))
        sessions: BrowserSessions = app.state.browser_sessions
        open_local = local_entry is not None and not no_open and _interactive_local_terminal()
        asyncio.run(_serve(server, listener, advertised, origin, sessions, open_local))


def _interactive_local_terminal() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty() and not any(
        os.environ.get(name) for name in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY")
    )


async def _serve(
    server: uvicorn.Server, listener: socket.socket, address: str, origin: WebOrigin,
    sessions: BrowserSessions, open_local: bool,
) -> None:
    serving = asyncio.create_task(server.serve(sockets=[listener]))
    try:
        while not server.started:
            if serving.done():
                await serving
                raise RuntimeError("Web 应用启动失败。")
            await asyncio.sleep(0.02)

        base = f"{address}/"
        print(f"访问地址 {base}", flush=True)
        if open_local:
            code = sessions.issue_launch_code(origin)
            try:
                opened = await asyncio.to_thread(webbrowser.open, f"{base}#launch_code={code}")
            except (OSError, webbrowser.Error):
                opened = False
            if not opened:
                print("无法自动打开浏览器，请访问上方地址。", flush=True)

        await serving
    finally:
        if not serving.done():
            server.should_exit = True
            await serving
