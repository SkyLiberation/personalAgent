from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from personal_agent.kernel.config import Settings
from personal_agent.kernel.logging_utils import setup_logging
from personal_agent.adapters.web.auth import AuthMiddleware, WEB_OWNER_PRINCIPAL, WebCredentials, register_auth_routes
from personal_agent.adapters.web.browser_sessions import BrowserSessions
from personal_agent.adapters.web.request_trust import WebRequestTrust
from personal_agent.adapters.web.context import WebAppContext, build_web_app_context
from personal_agent.adapters.web.routes import register_api_routes
from personal_agent.adapters.web.routes.owner_request import OwnerRequestRoute

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, *, skill_home: Path | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings.from_env()
    credentials = WebCredentials(WEB_OWNER_PRINCIPAL, settings.web.owner_key, settings.web.admin_key)
    trust = WebRequestTrust(settings.web.origins, settings.web.development_origin)
    log_file = setup_logging(settings.log_level)
    context = build_web_app_context(
        settings, owner=credentials.principal,
        skill_home=skill_home if skill_home is not None else Path.home(),
    )
    try:
        logger.info("Logging initialized at %s", log_file)
        return _assemble_app(context, credentials, trust)
    except BaseException:
        context.service.close()
        raise


def _assemble_app(
    context: WebAppContext, credentials: WebCredentials, trust: WebRequestTrust,
) -> FastAPI:
    settings = context.settings
    app = FastAPI(
        title="Personal Agent API",
        version="0.2.0",
        description="FastAPI backend for Personal Agent.",
        lifespan=_lifespan(context),
    )
    context.attach_to(app)

    sessions = BrowserSessions()
    app.state.browser_sessions = sessions
    app.router.route_class = OwnerRequestRoute
    app.add_middleware(
        AuthMiddleware, credentials=credentials, sessions=sessions, trust=trust,
        rate_limit_requests=settings.web.rate_limit_requests,
        rate_limit_window_seconds=settings.web.rate_limit_window_seconds,
    )
    register_auth_routes(app, credentials, sessions)
    register_api_routes(app, context)

    @app.api_route(
        "/api/{unknown_path:path}",
        methods=("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"),
    )
    def reject_unknown_api_route(unknown_path: str) -> None:
        raise HTTPException(
            status_code=404,
            detail=f"API route not found: /api/{unknown_path}",
        )

    frontend_dist = frontend_dist_dir().resolve()
    assets_dir = frontend_dist / "assets"
    if (frontend_dist / "index.html").is_file() and assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/")
        def serve_index() -> FileResponse:
            return FileResponse(frontend_dist / "index.html")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str) -> FileResponse:
            if full_path == "api" or full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API route not found")
            candidate = (frontend_dist / full_path).resolve()
            if not candidate.is_relative_to(frontend_dist):
                raise HTTPException(status_code=404)
            if candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(frontend_dist / "index.html")

    return app


def frontend_dist_dir() -> Path:
    workspace_frontend = Path.cwd() / "frontend"
    if (workspace_frontend / "vite.config.ts").is_file():
        return workspace_frontend / "dist"
    return Path(__file__).resolve().parents[4] / "frontend" / "dist"


def _lifespan(context: WebAppContext):
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            context.startup()
            yield
        finally:
            context.shutdown()

    return lifespan
