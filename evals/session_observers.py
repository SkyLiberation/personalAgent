"""Consume committed session changes on an evaluation-owned reader thread."""

from collections.abc import Callable
import logging
from threading import Event, Thread

from personal_agent.adapters.web.auth import WEB_OWNER_PRINCIPAL
from personal_agent.application.conversation.models import ConversationEvent, StepEndEvent, TurnStartEvent, UserMessageEvent
from personal_agent.application.conversation.observation.session_observation import InputChange, ObservationChanges, TurnChange
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.orchestration.runtime import AgentRuntime


_LOGGER = logging.getLogger(__name__)


class SessionObservers:
    def __init__(self, runtime: AgentRuntime, consumers: tuple[Callable[[ConversationEvent], None], ...]):
        self._runtime = runtime
        self._consumers = consumers
        self._positions: dict[str, str] = {}
        self._stop = Event()
        self._worker = Thread(target=self._run, name="eval-session-observers", daemon=True)
        self._worker.start()

    def close(self) -> None:
        self._stop.set()
        self._worker.join()

    def _publish(self, event: ConversationEvent) -> None:
        for consume in self._consumers:
            try:
                consume(event)
            except Exception:
                _LOGGER.exception("会话采集器处理已提交事件失败")

    def _read(self) -> None:
        owner = WEB_OWNER_PRINCIPAL
        for session_id in self._runtime.observation_sessions(owner):
            cursor = self._positions.get(session_id) or self._runtime.observation_beginning(owner, session_id)
            while (frame := self._runtime.observe_session(owner, session_id, cursor)) is not None:
                if isinstance(frame, ObservationChanges):
                    inputs = {item.client_request_id: item for item in frame.inputs}
                    for commit in frame.items:
                        for item in commit.items:
                            if isinstance(item, TurnChange):
                                scope = ExecutionScope(principal=owner, session_id=session_id, turn_id=item.turn_id)
                                if item.started:
                                    self._publish(TurnStartEvent(scope=scope))
                                    trace = self._runtime.observed_turn_revision(scope, item.revision)
                                    if (trace is not None and trace.goal_round is None and trace.job_result is None
                                            and trace.messages[-1].role == "user"):
                                        self._publish(UserMessageEvent(scope=scope, content=trace.messages[-1].content,
                                                                       source="user"))
                                for step in item.closed_steps:
                                    self._publish(StepEndEvent(scope=scope, step=step, revision=item.revision))
                            elif isinstance(item, InputChange) and item.mode == "steer" and item.bound_turn_id:
                                receipt = inputs.get(item.client_request_id)
                                if receipt is not None and receipt.text is not None:
                                    scope = ExecutionScope(principal=owner, session_id=session_id,
                                                           turn_id=item.bound_turn_id)
                                    self._publish(UserMessageEvent(scope=scope, content=receipt.text, source="steering"))
                cursor = frame.cursor
                self._positions[session_id] = cursor

    def _run(self) -> None:
        while True:
            try:
                self._read()
            except Exception:
                _LOGGER.exception("读取会话观察索引失败")
            if self._stop.wait(0.25):
                # The host has stopped accepting new work. Drain the remaining committed records.
                try:
                    self._read()
                except Exception:
                    _LOGGER.exception("停止前读取会话观察索引失败")
                return
