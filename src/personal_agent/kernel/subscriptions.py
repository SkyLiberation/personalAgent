"""Instance-local ordered bindings. Never run consumer code under the registry lock."""

import logging
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Lock, get_ident
from typing import Generic, TypeVar

from personal_agent.kernel.contracts.scope import ExecutionScope, SessionId, TurnId

_R = TypeVar("_R")
_T = TypeVar("_T")
_LOGGER = logging.getLogger(__name__)


class Bindings(Generic[_T]):
    def __init__(self) -> None:
        self._lock = Lock()
        self._items: dict[int, _T] = {}

    def __bool__(self) -> bool:
        with self._lock:
            return bool(self._items)

    def __iter__(self) -> Iterator[_T]:
        with self._lock:
            return iter(tuple(self._items.values()))

    @contextmanager
    def bind(self, item: _T, *, owner: object | None = None) -> Iterator[None]:
        key = id(item if owner is None else owner)
        with self._lock:
            if key in self._items:
                raise ValueError("同一实例不能重复绑定")
            self._items[key] = item
        try:
            yield
        finally:
            with self._lock:
                del self._items[key]


def notify(observers: Iterable[Callable[[_T], None]], event: _T) -> None:
    """Best-effort observation only. Synchronous controls must propagate errors."""
    for consume in observers:
        try:
            consume(event)
        except Exception:
            _LOGGER.exception("观察者处理 %s 失败", type(event).__name__)


@dataclass(frozen=True, slots=True)
class EventSelection:
    """Further restrict an already authorized subscription."""

    session_id: SessionId | None = None
    turn_id: TurnId | None = None
    kinds: frozenset[str] | None = None

    def includes(self, scope: ExecutionScope, kind: str) -> bool:
        return ((self.session_id is None or self.session_id == scope.session_id)
                and (self.turn_id is None or self.turn_id == scope.turn_id)
                and (self.kinds is None or kind in self.kinds))


def serial(handlers: Iterable[Callable[[_T], _R | None]], event: _T) -> _R | None:
    """A non-None decision ends the stage. Errors reach the caller."""
    for handler in handlers:
        result = handler(event)
        if result is not None:
            return result
    return None


def waterfall(
    handlers: Iterable[Callable[[_T, Callable[[], _R]], _R]],
    event: _T,
    terminal: Callable[[], _R],
) -> _R:
    """Nest synchronous strategies. A continuation cannot escape or dispatch twice."""
    chain = iter(handlers)
    owner = get_ident()

    def dispatch() -> _R:
        handler = next(chain, None)
        if handler is None:
            return terminal()
        available = True

        def proceed() -> _R:
            nonlocal available
            if not available or get_ident() != owner:
                raise RuntimeError("下游只能在本次同步处理期间调用一次")
            available = False
            return dispatch()

        try:
            return handler(event, proceed)
        finally:
            available = False

    return dispatch()
