"""Own subscription lifetime and cursor advancement independently of the transport."""

import asyncio
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass

from personal_agent.application.conversation.observation.session_observation import (
    ObservationChanges,
    ObservationSnapshot,
    SessionIdle,
    SessionObservation,
)
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId


@dataclass(frozen=True, slots=True)
class SessionObserver:
    _preflight: Callable[[AuthenticatedPrincipal], None]
    _views: SessionObservation

    async def wait(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SessionIdle:
        self._preflight(principal)
        idle = await self._views.wait(principal, session_id)
        self._preflight(principal)
        return idle

    async def follow(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, cursor: str | None
    ) -> AsyncGenerator[ObservationSnapshot | ObservationChanges | None, None]:
        """A None tick allows the transport to keep an idle connection open."""
        self._preflight(principal)
        loop = asyncio.get_running_loop()
        notified = asyncio.Event()
        with self._views.subscribe(principal, session_id, lambda: loop.call_soon_threadsafe(notified.set)):
            while True:
                notified.clear()
                self._preflight(principal)
                frame = await asyncio.to_thread(self._views.frame, principal, session_id, cursor)
                self._preflight(principal)
                yield frame
                if frame is not None:
                    cursor = frame.cursor
                    continue
                try:
                    await asyncio.wait_for(notified.wait(), timeout=3)
                except TimeoutError:
                    pass
