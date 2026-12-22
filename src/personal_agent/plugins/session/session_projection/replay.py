"""Recover each state from its own accepted prefix, then advance all to a single pinned head."""

import logging
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any, Protocol

from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId
from personal_agent.plugins.core.session_data.commits import SessionCommit

from .cache import Checkpoint, ProjectionCache, ProjectionHead
from .state import (
    Handles,
    ProjectionChange,
    ProjectionHandle,
    ProjectionSnapshot,
    States,
    fold,
)

_LOG = logging.getLogger(__name__)


ReadPage = Callable[[int, int], tuple[SessionCommit, ...]]


@dataclass(frozen=True, slots=True)
class ProjectionLog:
    """A complete prefix pinned by the caller's authorized read transaction."""

    head: ProjectionHead
    page: ReadPage


@dataclass(frozen=True, slots=True)
class CommitWindow:
    """Only changes since the observation cursor. No state from earlier pages."""

    after: int
    commits: tuple[SessionCommit, ...]


class ProjectionSource(Protocol):
    def projection_head(self, principal: AuthenticatedPrincipal, session_id: SessionId, *, cold: bool) -> ProjectionHead: ...

    def projection_page(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, after: int, through: int,
    ) -> tuple[SessionCommit, ...]: ...

    def subscribe(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, hint: Callable[[], None],
    ) -> AbstractContextManager[None]: ...


class ProjectionReader:
    def __init__(
        self, head: Callable[[bool], ProjectionHead], page: ReadPage, cache: ProjectionCache,
        handles: Handles, check: Callable[[], None],
    ) -> None:
        self._head = head
        self._page = page
        self._cache = cache
        self._handles = handles
        self._cached = {h.definition.key: h for h in handles if h.definition.cache is not None}
        self._check = check
        self._current: ProjectionSnapshot | None = None
        self._identity: str | None = None

    def _seed(self, head: ProjectionHead, values: States) -> dict[ProjectionHandle[Any], int]:
        positions = {}
        if not self._cached:
            return positions
        try:
            rows = self._cache.load(head, tuple(self._cached))
        except Exception:
            _LOG.warning("读取会话投影缓存失败，将从头重建", exc_info=True)
            return positions
        for row in rows:
            handle = self._cached.get(row.key)
            if handle is None or not 0 < row.through <= head.through:
                continue
            schema = handle.definition.cache
            if schema is None or row.version != schema.version:
                continue
            try:
                values[handle] = schema.decode(row.payload)
                positions[handle] = row.through
            except Exception:
                _LOG.warning("会话投影 %s 的检查点无效，将重建", row.key)
        return positions

    def _save(self, head: ProjectionHead, snapshot: ProjectionSnapshot, positions: dict[ProjectionHandle[Any], int]) -> None:
        rows = []
        for key, handle in self._cached.items():
            schema = handle.definition.cache
            if schema is None or positions.get(handle) == head.through:
                continue
            try:
                rows.append(Checkpoint(key, schema.version, head.through, schema.encode(snapshot[handle])))
            except Exception:
                _LOG.warning("会话投影 %s 无法保存为检查点", key, exc_info=True)
        if rows:
            try:
                self._cache.save(head, tuple(rows))
            except Exception:
                _LOG.warning("保存会话投影缓存失败，下次读取将重放", exc_info=True)

    def _commits(self, after: int, through: int) -> Iterator[SessionCommit]:
        while after < through:
            page = self._page(after, through)
            if not page or page[-1].seq > through:
                raise ConversationOperationConflict("会话投影读取位置失效")
            yield from page
            after = page[-1].seq

    def _rebuild(self, handle: ProjectionHandle[Any], through: int) -> object:
        _LOG.warning("会话投影 %s 从缓存接续失败，将从头重建", handle.definition.key)
        fresh = {handle: handle.definition.initial()}
        return fold(fresh, 0, self._commits(0, through))[handle]

    def refresh(self, changes: list[ProjectionChange] | None = None) -> ProjectionSnapshot:
        self._check()
        current = self._current
        head = self._head(current is None)
        positions = {}
        if current is None:
            values = {handle: handle.definition.initial() for handle in self._handles}
            positions = self._seed(head, values)
            after = min(positions.get(handle, 0) for handle in self._handles)
        else:
            if self._identity != head.identity or head.through < current.through:
                raise ConversationOperationConflict("会话投影日志身份或位置已改变")
            if current.through == head.through:
                return current
            values, after = current.stage(), current.through

        staged = fold(
            values, after, self._commits(after, head.through),
            positions=positions, rebuild=self._rebuild, changes=changes,
        )
        self._check()
        self._current, self._identity = staged, head.identity
        self._save(head, staged, positions)
        return staged
