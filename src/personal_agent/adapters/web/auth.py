from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, SecretStr
from starlette._utils import get_route_path
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from personal_agent.adapters.web.browser_sessions import BrowserSession, BrowserSessions, COOKIE_NAME, SESSION_LIFETIME_SECONDS
from personal_agent.adapters.web.request_trust import WebOrigin, WebRequestTrust
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.kernel.rate_limit import InMemoryRateLimiter

WEB_OWNER_PRINCIPAL = AuthenticatedPrincipal(tenant_id="personal-agent", user_id="owner")
_SESSION_PATH = "/api/auth/session"
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


@dataclass(frozen=True, slots=True)
class WebIdentity:
    principal: AuthenticatedPrincipal
    is_admin: bool = False
    session: BrowserSession | None = None


class WebCredentials:
    def __init__(
        self, principal: AuthenticatedPrincipal, owner_key: SecretStr | None, admin_key: SecretStr | None,
    ) -> None:
        if owner_key is None or not owner_key.get_secret_value().strip():
            raise ValueError("PERSONAL_AGENT_WEB_OWNER_KEY is required")
        if admin_key and admin_key == owner_key:
            raise ValueError("Web owner and admin keys must differ")
        self.principal = principal
        self._owner = _key_digest(owner_key.get_secret_value())
        self._admin = _key_digest(admin_key.get_secret_value()) if admin_key else None

    def owner_matches(self, key: str) -> bool:
        return compare_digest(_key_digest(key), self._owner)

    def authenticate(self, key: str) -> WebIdentity | None:
        digest = _key_digest(key)
        if compare_digest(digest, self._owner):
            return WebIdentity(self.principal)
        if self._admin is not None and compare_digest(digest, self._admin):
            return WebIdentity(self.principal, is_admin=True)
        return None


def _key_digest(value: str) -> bytes:
    return sha256(value.encode("utf-8", errors="surrogatepass")).digest()


class AuthMiddleware(BaseHTTPMiddleware):
    def __init__(
        self,
        app,
        *,
        credentials: WebCredentials,
        sessions: BrowserSessions,
        trust: WebRequestTrust,
        rate_limit_requests: int,
        rate_limit_window_seconds: int,
    ) -> None:
        super().__init__(app)
        self._credentials = credentials
        self._sessions = sessions
        self._trust = trust
        self._limiter = InMemoryRateLimiter()
        self._limit = rate_limit_requests
        self._window = rate_limit_window_seconds

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        target = self._trust.target(request)
        if target is None:
            return _error(400, "无效的 Web Host。")

        path = get_route_path(request.scope)
        if path == "/api/health" or not _protected_path(path):
            return await call_next(request)

        login = path == _SESSION_PATH and request.method == "POST"
        supplied, key = _request_key(request)
        source = self._trust.source(
            request, target, required=login or (
                not supplied and COOKIE_NAME in request.cookies and request.method not in _SAFE_METHODS
            ),
        )
        if source is None:
            return _error(403, "Web 请求来源不受信。")
        request.state.web_origin = source
        if login:
            client = request.client.host if request.client is not None else ""
            return self._rate_error(f"login:{client}") or await call_next(request)

        if supplied:
            identity = self._credentials.authenticate(key) if key is not None else None
        else:
            identity = self._authenticate_cookie(request, source)
        if identity is None:
            return _error(401, "需要有效的 Web 凭据。")
        request.state.web_identity = identity
        rate_error = None
        if path != _SESSION_PATH or request.method != "DELETE":
            rate_error = self._rate_error("admin" if identity.is_admin else "owner")
        response = rate_error or await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        if identity.session and response.headers.get("content-type", "").startswith("text/event-stream"):
            response.body_iterator = _active_stream(response.body_iterator, identity.session)
        return response

    def _authenticate_cookie(self, request: Request, origin: WebOrigin) -> WebIdentity | None:
        session = self._sessions.get(request.cookies.get(COOKIE_NAME), origin)
        return WebIdentity(self._credentials.principal, session=session) if session else None

    def _rate_error(self, bucket: str) -> JSONResponse | None:
        if self._limiter.allow(bucket, limit=self._limit, window_seconds=self._window):
            return None
        retry_after = self._limiter.retry_after(bucket, window_seconds=self._window)
        return _error(429, "请求过于频繁，请稍后重试。", headers={"Retry-After": str(retry_after)})


def _protected_path(path: str) -> bool:
    return path == "/api" or path.startswith("/api/") or path in {"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}


def _request_key(request: Request) -> tuple[bool, str | None]:
    authorization = request.headers.getlist("authorization")
    keys = request.headers.getlist("x-api-key")
    if not authorization and not keys:
        return False, None
    if len(authorization) + len(keys) != 1:
        return True, None
    if keys:
        return True, keys[0].strip() or None
    scheme, separator, value = authorization[0].partition(" ")
    return True, (value.strip() or None) if separator and scheme.lower() == "bearer" else None


async def _active_stream(body: AsyncIterator, session: BrowserSession) -> AsyncIterator:
    inactive = asyncio.create_task(session.wait_until_inactive())
    chunk = None
    try:
        while session.active:
            chunk = asyncio.ensure_future(anext(body))
            ready, _ = await asyncio.wait((inactive, chunk), return_when=asyncio.FIRST_COMPLETED)
            if inactive in ready or not session.active:
                return
            try:
                yield chunk.result()
            except StopAsyncIteration:
                return
    finally:
        inactive.cancel()
        if chunk is not None:
            chunk.cancel()
        await asyncio.gather(inactive, *((chunk,) if chunk is not None else ()), return_exceptions=True)


def _error(status: int, detail: str, *, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": detail}, headers=headers)


class BrowserLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner_key: SecretStr | None = None
    launch_code: SecretStr | None = None


def register_auth_routes(app: FastAPI, credentials: WebCredentials, sessions: BrowserSessions) -> None:
    @app.post(_SESSION_PATH, status_code=204)
    async def login(body: BrowserLogin, request: Request) -> Response:
        origin: WebOrigin = request.state.web_origin
        if body.owner_key is not None and body.launch_code is None:
            valid = credentials.owner_matches(body.owner_key.get_secret_value())
        elif body.launch_code is not None and body.owner_key is None:
            valid = sessions.consume_launch_code(body.launch_code.get_secret_value(), origin)
        else:
            raise HTTPException(422, "请提交一种登录凭据。")
        if not valid:
            raise HTTPException(401, "无效的登录凭据。")
        sessions.revoke(request.cookies.get(COOKIE_NAME))
        response = Response(status_code=204, headers={"Cache-Control": "no-store"})
        response.set_cookie(
            COOKIE_NAME, sessions.create(origin), max_age=SESSION_LIFETIME_SECONDS,
            secure=origin.secure, httponly=True, samesite="strict",
        )
        return response

    @app.get(_SESSION_PATH, status_code=204)
    async def session_status(request: Request) -> Response:
        _require_browser_session(request)
        return Response(status_code=204)

    @app.delete(_SESSION_PATH, status_code=204)
    async def logout(request: Request) -> Response:
        session = _require_browser_session(request)
        sessions.revoke(request.cookies.get(COOKIE_NAME))
        response = Response(status_code=204)
        response.delete_cookie(COOKIE_NAME, secure=session.origin.secure, httponly=True, samesite="strict")
        return response


def _require_browser_session(request: Request) -> BrowserSession:
    identity = request.state.web_identity
    if identity.session is None:
        raise HTTPException(401, "需要有效的浏览器登录会话。")
    return identity.session
