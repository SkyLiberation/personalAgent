"""One synchronous provider attempt. Only the waiting caller can commit its result."""

from collections.abc import Callable, Iterator
from concurrent.futures import Future
from contextlib import contextmanager
from datetime import UTC, datetime
from math import inf
from threading import TIMEOUT_MAX, Condition, Thread
from time import perf_counter
from typing import TypeVar

from personal_agent.capabilities.contracts.model_failure import ModelTimeoutKind

_T = TypeVar("_T")


class ModelWaitExpired(TimeoutError):
    def __init__(self, kind: ModelTimeoutKind, deadline_ms: float):
        super().__init__(f"model {kind} timeout")
        self.kind = kind
        self.deadline_ms = deadline_ms


class ModelWatchdog:
    """Race completion against idle (or total) time and an optional hard stop."""

    def __init__(
        self, *, started: float, seconds: float, streaming: bool, deadline_at: datetime | None,
        clock: Callable[[], float] = perf_counter,
    ) -> None:
        self._clock = clock
        self._started = started
        self._seconds = seconds
        self._streaming = streaming
        self._due = started + seconds
        self._hard = inf
        if deadline_at is not None:
            self._hard = clock() + max(0, (deadline_at - datetime.now(UTC)).total_seconds())
        self._condition = Condition()
        self._waiting_for_resume = False

    def _remaining(self, now: float) -> float:
        due = min(self._hard, self._due)
        left = due - now
        if left <= 0:
            kind: ModelTimeoutKind = "run" if due == self._hard else "stream_idle" if self._streaming else "response"
            raise ModelWaitExpired(kind, (due - self._started) * 1000)
        return min(left, TIMEOUT_MAX)

    @contextmanager
    def consuming(self) -> Iterator[None]:
        """Pause only for local work on a valid event. Never revive an expired wait."""
        with self._condition:
            self._remaining(self._clock())
            self._due = inf
        try:
            yield
        finally:
            with self._condition:
                self._due = self._clock() + self._seconds
                if self._waiting_for_resume:
                    self._condition.notify()

    def run(self, call: Callable[[], _T], operation: str) -> _T:
        result: Future[_T] = Future()

        finished: float | None = None

        def invoke() -> None:
            nonlocal finished
            try:
                with self._condition:
                    self._remaining(self._clock())
                result.set_result(call())
            except BaseException as error:
                result.set_exception(error)
            finally:
                with self._condition:
                    finished = self._clock()
                    self._condition.notify()

        with self._condition:
            self._remaining(self._clock())
            Thread(target=invoke, name=f"model-provider-{operation}", daemon=True).start()
            while finished is None:
                self._waiting_for_resume = self._due == inf
                self._condition.wait(self._remaining(self._clock()))
            self._remaining(finished)
        return result.result()
