"""Typed state and atomic folds over ordered session commits."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Generic, TypeVar, cast

from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.plugins.core.session_data.commits import Change, SessionCommit

from .cache import StateSchema

S = TypeVar("S")


@dataclass(frozen=True, slots=True)
class ProjectionDefinition(Generic[S]):
    """Pure transition. Only mutate private working state, never a change or external resource."""

    key: str
    initial: Callable[[], S]
    apply: Callable[[S, Change], S]
    cache: StateSchema[S] | None = None

    def __post_init__(self) -> None:
        if not self.key.strip() or not callable(self.initial) or not callable(self.apply):
            raise ValueError("投影需要唯一名称、初始状态和状态转换函数")
        if self.cache is not None and not isinstance(self.cache, StateSchema):
            raise TypeError("投影缓存需要 StateSchema")


@dataclass(frozen=True, slots=True, eq=False)
class ProjectionHandle(Generic[S]):
    definition: ProjectionDefinition[S]

    def state_of(self, snapshot: ProjectionSnapshot) -> S:
        return snapshot[self]


Handles = tuple[ProjectionHandle[Any], ...]
States = dict[ProjectionHandle[Any], object]


@dataclass(frozen=True, slots=True)
class ProjectionSnapshot:
    through: int
    _values: States

    def __getitem__(self, handle: ProjectionHandle[S]) -> S:
        return cast(S, deepcopy(self._values[handle]))

    def stage(self) -> States:
        return {handle: deepcopy(value) for handle, value in self._values.items()}


@dataclass(frozen=True, slots=True)
class ProjectionChange:
    previous: ProjectionSnapshot
    current: ProjectionSnapshot
    keys: tuple[str, ...]


def fold(
    values: States, through: int, commits: Iterable[SessionCommit], *,
    changes: list[ProjectionChange] | None = None,
    positions: dict[ProjectionHandle[Any], int] | None = None,
    rebuild: Callable[[ProjectionHandle[Any], int], object] | None = None,
) -> ProjectionSnapshot:
    for commit in commits:
        if commit.seq != through + 1:
            raise ConversationOperationConflict("会话投影提交序号不连续")
        previous = ProjectionSnapshot(through, values) if changes is not None else None
        if previous is not None:
            values = previous.stage()
        for handle in values:
            if positions and positions.get(handle, 0) >= commit.seq:
                continue
            try:
                for change in commit.items:
                    values[handle] = handle.definition.apply(values[handle], change)
            except Exception:
                if rebuild is None or not positions or handle not in positions:
                    raise
                # Discard even partial mutations from the failed commit. Never retry a clean fold.
                del positions[handle]
                values[handle] = rebuild(handle, commit.seq)
        through = commit.seq
        if changes is not None and previous is not None:
            keys = tuple(h.definition.key for h, state in values.items() if previous._values[h] != state)
            if keys:
                changes.append(ProjectionChange(previous, ProjectionSnapshot(through, values), keys))
    return ProjectionSnapshot(through, values)
