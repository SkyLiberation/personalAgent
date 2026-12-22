"""Deployment-owned registration, authorized readers and post-commit subscriptions."""

import logging
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from threading import Lock
from typing import Any, TypeVar

from personal_agent.application.conversation.errors import ConversationOperationNotFound
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId

from .cache import ProjectionCache
from .replay import CommitWindow, ProjectionLog, ProjectionReader, ProjectionSource
from .state import (
    Handles,
    ProjectionChange,
    ProjectionDefinition,
    ProjectionHandle,
    ProjectionSnapshot,
    fold,
)

S = TypeVar("S")
_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ProjectionCatalog:
    entries: tuple[tuple[str, ProjectionDefinition[Any]], ...]

    def __post_init__(self) -> None:
        seen = set()
        for owner, definition in self.entries:
            namespace, _, local_name = definition.key.rpartition(".")
            if namespace != owner or not local_name.strip():
                raise ValueError(f"会话投影名称须为 {owner}.投影名")
            if definition.key in seen:
                raise ValueError(f"会话投影已注册 {definition.key!r}")
            seen.add(definition.key)


class _Subscription:
    """Serialize publication. A callback may commit again, so never hold a lock while calling it."""

    def __init__(self, reader: ProjectionReader, listener: Callable[[ProjectionChange], None]) -> None:
        self._reader = reader
        self._listener = listener
        self._lock = Lock()
        self._pending = self._running = self._closed = False
        self.resources = ExitStack()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self.resources.close()

    def poll(self) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("投影订阅已关闭")
            if self._running:
                self._pending = True
                return
            self._running = True
        try:
            while True:
                changes: list[ProjectionChange] = []
                self._reader.refresh(changes)
                for change in changes:
                    with self._lock:
                        if self._closed:
                            break
                    try:
                        self._listener(change)
                    except Exception:
                        _LOG.exception("会话投影订阅者处理提交 %d 失败", change.current.through)
                with self._lock:
                    if self._closed or not self._pending:
                        self._running = False
                        return
                    self._pending = False
        except BaseException:
            with self._lock:
                self._running = False
            raise


class ProjectionRegistry:
    def __init__(
        self, source: ProjectionSource, authorize: Callable[[AuthenticatedPrincipal], None],
        catalog: ProjectionCatalog, cache: ProjectionCache,
    ) -> None:
        self._source = source
        self._authorize = authorize
        self._cache = cache
        self._lock = Lock()
        self._active = {definition.key: ProjectionHandle(definition) for _, definition in catalog.entries}
        self._subscriptions: dict[_Subscription, Handles] = {}
        self._closed = False

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._active.clear()
            subscriptions = tuple(self._subscriptions)
            self._subscriptions.clear()
        for subscription in subscriptions:
            subscription.close()

    def handle(self, definition: ProjectionDefinition[S]) -> ProjectionHandle[S]:
        with self._lock:
            handle = self._active.get(definition.key)
            if handle is None or handle.definition is not definition:
                raise KeyError(definition.key)
            return handle

    @contextmanager
    def register(self, definition: ProjectionDefinition[S]) -> Iterator[ProjectionHandle[S]]:
        """Short-lived registrations never read or replace a deployment checkpoint."""
        if definition.cache is not None:
            raise ValueError("持久化投影须通过 Plugin.session_projections 声明")
        key = definition.key
        handle = ProjectionHandle(definition)
        with self._lock:
            if self._closed:
                raise RuntimeError("会话投影注册表已关闭")
            if key in self._active:
                raise ValueError(f"会话投影已注册 {key!r}")
            self._active[key] = handle
        try:
            yield handle
        finally:
            with self._lock:
                self._active.pop(key, None)
                expired = [s for s, handles in self._subscriptions.items() if handle in handles]
                for subscription in expired:
                    del self._subscriptions[subscription]
            for subscription in expired:
                subscription.close()

    def _require_active(self, handles: Handles) -> None:
        with self._lock:
            if self._closed or any(self._active.get(h.definition.key) is not h for h in handles):
                raise RuntimeError("会话投影已释放或不属于当前部署")

    def _validate(self, handles: Handles) -> None:
        if not handles or len(set(handles)) != len(handles):
            raise ValueError("请选择非空且不重复的会话投影")
        self._require_active(handles)

    def project(
        self, source: ProjectionLog | CommitWindow, *handles: ProjectionHandle[Any],
    ) -> ProjectionSnapshot:
        """Consume an already authorized snapshot without opening a second storage transaction."""
        self._validate(handles)
        if isinstance(source, CommitWindow):
            snapshot = fold({h: h.definition.initial() for h in handles}, source.after, source.commits)
            self._require_active(handles)
            return snapshot
        reader = ProjectionReader(
            lambda cold: source.head, source.page, self._cache, handles, lambda: self._require_active(handles),
        )
        return reader.refresh()

    def _open(self, principal: AuthenticatedPrincipal, session_id: SessionId, handles: Handles) -> ProjectionReader:
        self._authorize(principal)
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("会话不存在")
        self._validate(handles)

        def check() -> None:
            self._authorize(principal)
            self._require_active(handles)

        return ProjectionReader(
            lambda cold: self._source.projection_head(principal, session_id, cold=cold),
            lambda after, through: self._source.projection_page(principal, session_id, after, through),
            self._cache, handles, check,
        )

    @contextmanager
    def reader(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, *handles: ProjectionHandle[Any],
    ) -> Iterator[Callable[[], ProjectionSnapshot]]:
        reader = self._open(principal, session_id, handles)
        lock = Lock()

        def refresh() -> ProjectionSnapshot:
            with lock:
                if reader is None:
                    raise RuntimeError("会话投影读取器已关闭")
                return reader.refresh()

        try:
            yield refresh
        finally:
            with lock:
                reader = None

    @contextmanager
    def subscribe(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, *handles: ProjectionHandle[Any],
        listener: Callable[[ProjectionChange], None],
    ) -> Iterator[Callable[[], None]]:
        """Watch future changes. Poll explicitly to catch commits from other processes."""
        reader = self._open(principal, session_id, handles)
        reader.refresh()
        subscription = _Subscription(reader, listener)
        try:
            subscription.resources.enter_context(self._source.subscribe(principal, session_id, subscription.poll))
            with self._lock:
                self._subscriptions[subscription] = handles
            # Catch a commit or disposal in the gap between taking the baseline and listening.
            subscription.poll()
            yield subscription.poll
        finally:
            with self._lock:
                self._subscriptions.pop(subscription, None)
            subscription.close()
