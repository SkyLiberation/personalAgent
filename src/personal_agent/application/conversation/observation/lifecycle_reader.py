"""Read committed lifecycle events without materializing Web observation frames."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
    SessionId,
)
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.subscriptions import EventSelection, notify

from ..errors import ConversationOperationConflict
from ..session_events import SessionConsumer, SessionEvent, TurnLifecycle
from .activity import TurnActivityFacts
from personal_agent.plugins.core.session_data.commits import SessionCommit, TurnChange

SelectLifecycle = Callable[[int, tuple[SessionCommit, ...]], tuple[TurnChange, ...]]


@dataclass(frozen=True, slots=True)
class LifecycleRevision:
    number: int
    facts: TurnActivityFacts


@dataclass(frozen=True, slots=True)
class LifecyclePage:
    through: int
    revisions: tuple[LifecycleRevision, ...]


class LifecycleSource(Protocol):
    def lifecycle_heads(self, principal: AuthenticatedPrincipal) -> tuple[tuple[SessionId, int], ...]: ...

    def read_lifecycle(self, principal: AuthenticatedPrincipal, session_id: SessionId, after: int,
                       select: SelectLifecycle) -> LifecyclePage: ...


@dataclass(slots=True)
class _SessionPosition:
    through: int = 0
    closed_through: int = -1
    active: dict[ExecutionScope, TurnLifecycle] = field(default_factory=dict)


class LifecycleReader:
    """A single subscriber group with a private cursor per authorized session."""

    def __init__(self, source: LifecycleSource, principal: AuthenticatedPrincipal, *,
                 authorize: Callable[[], None], consumers: tuple[SessionConsumer, ...], prompts: PromptCatalog,
                 select: SelectLifecycle, selection: EventSelection = EventSelection()):
        self._select = select
        if not consumers or not all(callable(item) for item in consumers):
            raise TypeError("会话观察需要可调用的消费者")
        if len({id(item) for item in consumers}) != len(consumers):
            raise ValueError("同一消费者不能重复订阅")
        self._selection = selection
        self._source = source
        self._principal = principal
        self._authorize = authorize
        self._consumers = consumers
        self._prompts = prompts
        self._sessions: dict[SessionId, _SessionPosition] = {}

    def _publish(self, event: SessionEvent) -> None:
        if self._selection.includes(event.scope, event.type):
            notify(self._consumers, event)

    def close(self) -> None:
        self._consumers = ()
        self._sessions.clear()

    def poll(self) -> None:
        if not self._consumers:
            raise RuntimeError("会话订阅已关闭")
        self._authorize()
        errors = []
        for session_id, maximum in self._source.lifecycle_heads(self._principal):
            if self._selection.session_id is not None and self._selection.session_id != session_id:
                continue
            try:
                self._drain(session_id, maximum)
            except Exception as exc:
                errors.append(exc)
        if errors:
            raise ExceptionGroup("读取会话生命周期失败", errors)

    def _drain(self, session_id: SessionId, maximum: int) -> None:
        position = self._sessions.setdefault(session_id, _SessionPosition())
        while position.through < maximum:
            page = self._source.read_lifecycle(self._principal, session_id, position.through, self._select)
            if page.through <= position.through:
                raise ConversationOperationConflict("会话提交位置未推进")
            for revision in page.revisions:
                trace = revision.facts.trace
                scope = trace.turn_scope
                if (scope.principal != self._principal or scope.session_id != session_id
                        or session_id.startswith("child_") or trace.source_platform != "web"):
                    raise ConversationOperationConflict("轮次不在当前会话的观察范围")
                if self._selection.turn_id is not None and self._selection.turn_id != scope.turn_id:
                    continue
                # A gap can replay the full timeline. Only unfinished turns retain individual positions.
                if revision.number <= position.closed_through and scope not in position.active:
                    continue
                turn = position.active.setdefault(scope, TurnLifecycle())
                terminal = revision.facts.terminal
                turn.advance(trace, self._publish, self._prompts, terminal=terminal)
                if terminal is not None:
                    del position.active[scope]
                    position.closed_through = max(position.closed_through, revision.number)
            position.through = page.through
