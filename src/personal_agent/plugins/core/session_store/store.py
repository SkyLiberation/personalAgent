"""Deployment-owned live sessions. Durable history and leases belong to session-data."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import Lock, Thread, current_thread

from personal_agent.application.conversation.errors import (
    ConversationOperationConflict,
    ConversationWriterBusy,
)
from personal_agent.application.conversation.history_models import HistoryActivation
from personal_agent.application.conversation.models import (
    ConversationMessage,
    ConversationTurnView,
    InteractionTrace,
)
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    SessionId,
    TurnId,
)
from personal_agent.plugins.core.session.surface import SessionSurface
from personal_agent.plugins.core.session_data.journal import (
    ReadonlySessionData,
    SessionData,
    SessionSnapshot,
)

from .surface import replay_surface

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True, eq=False)
class SessionRef:
    """Opaque identity of one opening. Safe to retain across threads, with no data access."""

    principal: AuthenticatedPrincipal
    session_id: SessionId
    previous_turn_id: TurnId | None


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionHooks:
    """Trusted deployment callbacks. Each plugin owns its resources by exact SessionRef."""

    created: Callable[[SessionRef], None] | None = None
    flush: Callable[[SessionRef], None] | None = None
    disposed: Callable[[SessionRef], None] | None = None

    def __post_init__(self) -> None:
        callbacks = (self.created, self.flush, self.disposed)
        if not any(fn is not None for fn in callbacks) or any(fn is not None and not callable(fn) for fn in callbacks):
            raise TypeError("会话扩展至少需要一个有效的生命周期回调")


@dataclass(slots=True)
class _Lease:
    reader: ReadonlySessionData | None
    owner: Thread = field(default_factory=current_thread)
    ready: bool = False

    def require(self) -> ReadonlySessionData:
        if self.reader is None or self.owner is not current_thread() or not self.ready:
            raise RuntimeError("会话未激活、已退出或不属于当前写入线程")
        return self.reader


@dataclass(frozen=True, slots=True, eq=False)
class Session:
    """Borrowed writer-side view. A later opening cannot revive this instance."""

    ref: SessionRef
    _lease: _Lease

    @property
    def principal(self) -> AuthenticatedPrincipal:
        return self.ref.principal

    @property
    def session_id(self) -> SessionId:
        return self.ref.session_id

    def snapshot(self) -> SessionSnapshot:
        return self._lease.require().open(self.principal, self.session_id)

    def last_turn(self) -> InteractionTrace | None:
        return self._lease.require().last_turn(principal=self.principal, session_id=self.session_id)

    def get(self, turn_id: TurnId) -> InteractionTrace | None:
        trace = self._lease.require().get(turn_id)
        if trace is not None:
            self._require_member(trace)
        return trace

    def _require_member(self, trace: InteractionTrace) -> None:
        if (trace.principal, trace.session_id) != (self.principal, self.session_id):
            raise PermissionError("轮次不属于当前会话")

    def predecessor(self, *, create: bool | None) -> InteractionTrace | None:
        tail = self.last_turn()
        if create and tail is not None:
            raise ConversationOperationConflict("会话已存在")
        return tail

    def can_extend(self, tail: InteractionTrace) -> bool:
        self._lease.require()
        self._require_member(tail)
        return not tail.has_unsettled_commands and not any(
            item.receipt is None or item.receipt.status == "unknown" for item in tail.workspace_changes
        )

    def surface(
        self, branch: tuple[InteractionTrace, ...], *, candidate: HistoryActivation | None = None,
        origin: InteractionTrace | None = None,
    ) -> SessionSurface:
        """Read the selected task branch within this opening, including an optional preview."""
        self._lease.require()
        if branch:
            self._require_member(branch[-1])
        return replay_surface(branch, candidate=candidate, context_origins=(origin,) if origin is not None else ())

    def delivered_history(
        self, tail: InteractionTrace, view: ConversationTurnView | None,
    ) -> tuple[ConversationMessage, ...] | None:
        """Only the delivered assistant message can extend the committed prefix."""
        if (not self.can_extend(tail) or view is None
                or (view.session_id, view.turn_id) != (self.session_id, tail.turn_id)
                or view.disposition in {"confirmation_required", "waiting_results", "plan_ready", "question_required"}
                or view.pending_interaction is not None):
            return None
        return (*tail.messages, view.message)


class SessionStore:
    def __init__(self, data: SessionData, hooks: tuple[SessionHooks, ...]) -> None:
        self._data = data
        self._hooks = hooks
        self._lock = Lock()
        self._active: dict[tuple[AuthenticatedPrincipal, SessionId], Session] = {}
        self._closed = False

    def close(self) -> None:
        # Only the writer thread can release the physical lease and unwind its callbacks.
        with self._lock:
            self._closed = True
            for session in self._active.values():
                session._lease.reader = None

    def get(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SessionRef | None:
        with self._lock:
            session = self._active.get((principal, session_id))
            return session.ref if session is not None and not self._closed else None

    def list(self, principal: AuthenticatedPrincipal) -> tuple[SessionRef, ...]:
        with self._lock:
            if self._closed:
                return ()
            return tuple(session.ref for session in self._active.values() if session.principal == principal)

    def _borrow(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> Session | None:
        with self._lock:
            self._require_open()
            session = self._active.get((principal, session_id))
            if session is not None:
                if session._lease.owner is not current_thread():
                    raise ConversationWriterBusy("会话已有写入者")
                session._lease.require()
            return session

    def current(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SessionRef:
        return self.require_active(principal, session_id).ref

    def require_active(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> Session:
        """Borrow the current writer without opening a new lifetime."""
        session = self._borrow(principal, session_id)
        if session is None:
            raise RuntimeError("当前线程未进入该会话")
        return session

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("会话服务已关闭")

    @contextmanager
    def open(
        self, principal: AuthenticatedPrincipal, session_id: SessionId,
    ) -> Iterator[tuple[Session, SessionSnapshot]]:
        """Start a new writer lifetime and give the scheduler the exact opening snapshot."""
        key = principal, session_id
        with self._lock:
            self._require_open()
            if key in self._active:
                raise ConversationWriterBusy("会话已登记")
        with self._data.open_writer(principal, session_id) as reader:
            snapshot = reader.open(principal, session_id)
            ref = SessionRef(principal, session_id, snapshot.tail.turn_id if snapshot.tail else None)
            session = Session(ref, _Lease(reader))
            with self._publish(session):
                yield session, snapshot

    @contextmanager
    def _publish(self, session: Session) -> Iterator[None]:
        key = session.principal, session.session_id
        with self._lock:
            self._require_open()
            if key in self._active:
                raise ConversationWriterBusy("会话已登记")
            self._active[key] = session
        started: list[SessionHooks] = []
        try:
            for hooks in self._hooks:
                started.append(hooks)
                if hooks.created is not None:
                    hooks.created(session.ref)
            with self._lock:
                self._require_open()
                session._lease.ready = True
            yield
            session._lease.ready = False
            self._flush(session.ref)
        finally:
            with self._lock:
                session._lease.reader = None
                del self._active[key]
            for hooks in reversed(started):
                if hooks.disposed is not None:
                    try:
                        hooks.disposed(session.ref)
                    except Exception:
                        _LOG.exception("会话扩展释放失败")

    def _flush(self, ref: SessionRef) -> None:
        failures = []
        for hooks in self._hooks:
            if hooks.flush is not None:
                try:
                    hooks.flush(ref)
                except Exception as error:
                    failures.append(error)
        if failures:
            raise ExceptionGroup("会话扩展刷新失败", failures)

    @contextmanager
    def enter(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> Iterator[Session]:
        """Join a writer on its owning thread or open one for a direct turn."""
        active = self._borrow(principal, session_id)
        if active is not None:
            yield active
            return
        with self.open(principal, session_id) as (session, _):
            yield session

    @contextmanager
    def turn(self, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: TurnId) -> Iterator[Session]:
        with self.enter(principal, session_id) as session, self._data.exclusive_run(turn_id):
            yield session
