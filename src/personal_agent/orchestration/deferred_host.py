"""Scan durable sources and schedule one Conversation driver per ready session."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
import logging
from threading import Event, Thread
from time import monotonic

from personal_agent.application.conversation.errors import ConversationWriterBusy
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId


logger = logging.getLogger(__name__)
SessionScope = tuple[AuthenticatedPrincipal, SessionId]


class DeferredHost:
    def __init__(self, *, ready: Callable[[], tuple[SessionScope, ...]],
                 advance: Callable[[AuthenticatedPrincipal, SessionId], object], agents=None, bash=None) -> None:
        self._ready = ready
        self._advance = advance
        self._agents = agents
        self._bash = bash
        self._stop = Event()
        self._wake = Event()
        self._worker: Thread | None = None
        self._sessions = ThreadPoolExecutor(max_workers=2, thread_name_prefix="conversation-resume")

    def start(self) -> None:
        if self._worker is not None:
            return
        if self._bash is not None:
            self._bash.start_background()
        self._worker = Thread(target=self._run, name="deferred-work-driver", daemon=True)
        self._worker.start()

    def close(self) -> None:
        self._stop.set()
        self.wake()
        if self._worker is not None:
            self._worker.join()
        self._sessions.shutdown(wait=True, cancel_futures=True)
        if self._agents is not None:
            self._agents.shutdown()
        if self._bash is not None:
            self._bash.stop_background()

    def wake(self) -> None:
        self._wake.set()

    def _run(self) -> None:
        active: dict[SessionScope, Future] = {}
        retry_at: dict[SessionScope, float] = {}
        cursor = 0
        while not self._stop.is_set():
            try:
                if self._agents is not None:
                    self._agents.pump()
                for scope, result in tuple(active.items()):
                    if result.done():
                        del active[scope]
                        try:
                            if not result.result():
                                retry_at[scope] = monotonic() + 1
                        except ConversationWriterBusy:
                            pass
                        except Exception:
                            logger.exception("Deferred Conversation advance failed for %s", scope[1])
                            retry_at[scope] = monotonic() + 2
                ready = self._ready()
                now = monotonic()
                retry_at = {scope: at for scope, at in retry_at.items() if at > now}
                if ready:
                    cursor %= len(ready)
                for scope in (*ready[cursor:], *ready[:cursor]):
                    if len(active) >= 2:
                        break
                    if scope not in active and scope not in retry_at:
                        active[scope] = self._sessions.submit(self._advance, *scope)
                        cursor = ready.index(scope) + 1
            except Exception:
                logger.exception("Deferred work scan failed")
            self._wake.wait(0.25 if active else 0.5)
            self._wake.clear()
