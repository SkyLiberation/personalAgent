"""Schedule the application's committed-event reader outside the serving thread."""

import logging
from contextlib import ExitStack
from threading import Event, Thread

from personal_agent.adapters.web.auth import WEB_OWNER_PRINCIPAL
from personal_agent.application.conversation.session_events import SessionConsumer
from personal_agent.orchestration.runtime import AgentRuntime

_LOGGER = logging.getLogger(__name__)


class SessionObservers:
    def __init__(self, runtime: AgentRuntime, consumers: tuple[SessionConsumer, ...]):
        self._resources = ExitStack()
        self._reader = self._resources.enter_context(runtime.project_session(WEB_OWNER_PRINCIPAL, consumers))
        self._stop = Event()
        self._worker = Thread(target=self._run, name="eval-session-observers", daemon=True)
        try:
            self._worker.start()
        except BaseException:
            self._resources.close()
            raise

    def close(self) -> None:
        self._stop.set()
        self._worker.join()
        self._resources.close()

    def _run(self) -> None:
        while True:
            try:
                self._reader.poll()
            except Exception:
                _LOGGER.exception("读取会话观察索引失败")
            if self._stop.wait(0.25):
                break
        # The server has stopped accepting work. Drain the remaining committed records.
        try:
            self._reader.poll()
        except Exception:
            _LOGGER.exception("停止前读取会话观察索引失败")
