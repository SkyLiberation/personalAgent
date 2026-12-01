from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from secrets import token_urlsafe
from time import monotonic

from personal_agent.adapters.web.request_trust import WebOrigin

COOKIE_NAME = "personal_agent_session"
SESSION_LIFETIME_SECONDS = 8 * 60 * 60
LAUNCH_LIFETIME_SECONDS = 60


@dataclass(frozen=True, slots=True)
class BrowserSession:
    origin: WebOrigin
    expires_at: float
    revoked: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def active(self) -> bool:
        return not self.revoked.is_set() and monotonic() < self.expires_at

    async def wait_until_inactive(self) -> None:
        try:
            async with asyncio.timeout(max(0, self.expires_at - monotonic())):
                await self.revoked.wait()
        except TimeoutError:
            return


@dataclass(frozen=True, slots=True)
class _LaunchCode:
    origin: WebOrigin
    expires_at: float


class BrowserSessions:
    """Process-local credentials owned by the Web app's event loop."""

    def __init__(self) -> None:
        self._sessions: dict[str, BrowserSession] = {}
        self._launch_codes: dict[str, _LaunchCode] = {}

    def create(self, origin: WebOrigin) -> str:
        self._drop_inactive()
        token = token_urlsafe(32)
        self._sessions[token] = BrowserSession(origin, monotonic() + SESSION_LIFETIME_SECONDS)
        return token

    def get(self, token: str | None, origin: WebOrigin) -> BrowserSession | None:
        session = self._sessions.get(token) if token else None
        if session is None or origin != session.origin:
            return None
        if session.active:
            return session
        self.revoke(token)
        return None

    def revoke(self, token: str | None) -> None:
        session = self._sessions.pop(token, None) if token else None
        if session:
            session.revoked.set()

    def issue_launch_code(self, origin: WebOrigin) -> str:
        if not origin.loopback or origin.secure:
            raise ValueError("Launch codes require a local HTTP Web origin")
        self._drop_inactive()
        token = token_urlsafe(32)
        self._launch_codes[token] = _LaunchCode(origin, monotonic() + LAUNCH_LIFETIME_SECONDS)
        return token

    def consume_launch_code(self, token: str, origin: WebOrigin) -> bool:
        code = self._launch_codes.get(token)
        if code is None or code.origin != origin:
            return False
        del self._launch_codes[token]
        return monotonic() < code.expires_at

    def _drop_inactive(self) -> None:
        for token, session in tuple(self._sessions.items()):
            if not session.active:
                self.revoke(token)
        now = monotonic()
        self._launch_codes = {
            token: code for token, code in self._launch_codes.items() if now < code.expires_at
        }
