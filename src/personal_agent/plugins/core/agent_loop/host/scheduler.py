"""One deployment scheduler. Only the coordinator touches pending work and active futures."""

import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event, Lock, Thread
from time import monotonic

from personal_agent.application.conversation.errors import ConversationWriterBusy
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId

from .drive import SessionDrive, SessionScope

_LOG = logging.getLogger(__name__)
_WORKERS = 2


class LoopScheduler:
    def __init__(
        self, drive: SessionDrive, *, pump_agents: Callable[[], int] | None, start_jobs: Callable[[], None] | None,
    ) -> None:
        self._drive = drive
        self._pump_agents = pump_agents
        self._start_jobs = start_jobs
        self._lock = Lock()
        self._changed = Event()
        self._closed = False
        self._worker: Thread | None = None
        self._signals: dict[SessionScope, None] = {}
        self._pending: dict[SessionScope, None] = {}
        self._active: dict[SessionScope, Future[bool]] = {}
        self._retry_at: dict[SessionScope, float] = {}

    def start(self) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("会话调度器已关闭")
            if self._worker is not None:
                return
            if self._start_jobs is not None:
                self._start_jobs()
            worker = Thread(target=self._run, name="agent-loop", daemon=True)
            worker.start()
            self._worker = worker

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._signals.clear()
            self._changed.set()
            worker = self._worker
        if worker is not None:
            worker.join()

    def wake(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None:
        with self._lock:
            if not self._closed:
                self._signals[principal, session_id] = None
                self._changed.set()

    def _run(self) -> None:
        with ThreadPoolExecutor(max_workers=_WORKERS, thread_name_prefix="agent-session") as pool:
            while True:
                with self._lock:
                    if self._closed:
                        break
                    self._changed.clear()
                    self._pending.update(self._signals)
                    self._signals.clear()
                self._collect()
                if self._pump_agents is not None:
                    try:
                        self._pump_agents()
                    except Exception:
                        _LOG.exception("子任务扫描失败")
                try:
                    self._schedule(pool)
                except Exception:
                    _LOG.exception("会话调度失败")
                self._changed.wait(0.25 if self._active or self._retry_at else 0.5)
        # The pool has drained. Observe final failures without scheduling any further work.
        self._collect()
        self._pending.clear()
        self._retry_at.clear()

    def _collect(self) -> None:
        now = monotonic()
        self._retry_at = {scope: at for scope, at in self._retry_at.items() if at > now}
        for scope, result in tuple(self._active.items()):
            if not result.done():
                continue
            del self._active[scope]
            try:
                if result.result():
                    # An advance may have armed a Goal or made the next input eligible.
                    self._pending[scope] = None
                elif scope not in self._pending:
                    self._retry_at[scope] = now + 1
            except ConversationWriterBusy:
                self._pending[scope] = None
                self._retry_at[scope] = now + 0.25
            except Exception:
                _LOG.exception("会话推进失败 %s", scope[1])
                self._retry_at[scope] = now + 2

    def _schedule(self, pool: ThreadPoolExecutor) -> None:
        ready = self._drive.ready()
        for scope in ready:
            if scope not in self._active:
                self._pending[scope] = None
        eligible = set(ready)
        for scope in tuple(self._pending):
            if len(self._active) >= _WORKERS:
                break
            if scope in self._active or scope in self._retry_at:
                continue
            # A signal carries no input or authority. Re-check after withdrawal, pause or another writer.
            if scope not in eligible and not self._drive.goal_armed(scope):
                del self._pending[scope]
                continue
            with self._lock:
                if self._closed:
                    return
                result = pool.submit(self._drive.advance, *scope)
                self._active[scope] = result
                del self._pending[scope]
            result.add_done_callback(self._completed)

    def _completed(self, _: Future[bool]) -> None:
        self._changed.set()
