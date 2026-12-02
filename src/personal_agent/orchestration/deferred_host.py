"""Host lifecycle for durable execution producers and their parent Conversation wakeups."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
import logging
from threading import Event, Thread

from personal_agent.application.conversation.errors import ConversationWriterBusy
from personal_agent.kernel.contracts.background import ParentTaskBinding


logger = logging.getLogger(__name__)


class DeferredHost:
    def __init__(self, *, ready: Callable[[], tuple[ParentTaskBinding, ...]],
                 resume: Callable[[ParentTaskBinding], object], agents=None, bash=None) -> None:
        self._ready = ready
        self._resume = resume
        self._agents = agents
        self._bash = bash
        self._stop = Event()
        self._worker: Thread | None = None
        self._parents = ThreadPoolExecutor(max_workers=2, thread_name_prefix="conversation-resume")

    def start(self) -> None:
        if self._worker is not None:
            return
        if self._bash is not None:
            self._bash.start_background()
        self._worker = Thread(target=self._run, name="deferred-work-driver", daemon=True)
        self._worker.start()

    def close(self) -> None:
        self._stop.set()
        if self._worker is not None:
            self._worker.join()
        self._parents.shutdown(wait=True, cancel_futures=True)
        if self._agents is not None:
            self._agents.shutdown()
        if self._bash is not None:
            self._bash.stop_background()

    def _run(self) -> None:
        active: dict[ParentTaskBinding, Future] = {}
        while not self._stop.is_set():
            try:
                if self._agents is not None:
                    self._agents.pump()
                for parent, result in tuple(active.items()):
                    if result.done():
                        del active[parent]
                        try:
                            result.result()
                        except ConversationWriterBusy:
                            pass
                        except Exception:
                            logger.exception("Deferred Conversation resume failed for %s", parent.turn_id)
                for parent in self._ready():
                    if len(active) >= 2:
                        break
                    if parent not in active:
                        active[parent] = self._parents.submit(self._resume, parent)
            except Exception:
                logger.exception("Deferred work scan failed")
            self._stop.wait(0.25 if active else 0.5)
