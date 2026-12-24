"""One append handle per session. Only complete, durable transactions become visible."""

import os
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from threading import Lock

from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    SessionId,
    TurnId,
)
from personal_agent.plugins.core.session_data.commits import Scope
from personal_agent.plugins.core.session_data.journal import (
    session_lock_key,
    validate_turn_ref,
)
from personal_agent.plugins.core.session_data.journal_lock import exclusive_run_lock
from personal_agent.plugins.core.session_data.persisted.events import Frame, SessionView


class SessionLog:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = Lock()
        self._view: SessionView | None = None
        self._offset = 0
        self._identity: tuple[int, int] | None = None

    def _publication(self, *, reader: bool):
        # Readers of a growing prefix must not observe a write before fsync or rollback.
        path = self.path.with_name(".publish.lock")
        return exclusive_run_lock(
            os.path.normcase(str(path)), path if not reader or path.exists() else None, blocking=True, read_only=reader
        )

    def read(self) -> SessionView | None:
        with self._lock:
            try:
                stat = self.path.stat()
            except FileNotFoundError:
                if self._view is not None:
                    raise ConversationOperationConflict("已加载的会话日志丢失") from None
                return None
            identity = (stat.st_dev, stat.st_ino)
            if self._identity not in (None, identity) or stat.st_size < self._offset:
                raise ConversationOperationConflict("已加载的会话日志遭替换或截断")
            if stat.st_size == self._offset:
                return self._view
            view = self._view
            offset = self._offset
            with self._publication(reader=True), self.path.open("rb") as source:
                source.seek(offset)
                for line in source:
                    if not line.endswith(b"\n"):
                        break
                    frame = Frame.model_validate_json(line)
                    if view is None:
                        if canonical_digest(frame.scope) != self.path.parent.name:
                            raise ConversationOperationConflict("会话日志目录与身份不符")
                        view = SessionView(frame.scope)
                    view = view.apply(frame)
                    offset += len(line)
            self._identity, self._view, self._offset = identity, view, offset
            return view

    def append(self, before: SessionView, frame: Frame, live: dict[TurnId, InteractionTrace]) -> None:
        after = before.apply(frame, live)
        encoded = frame.model_dump_json(exclude_unset=False, warnings="error").encode() + b"\n"
        with self._lock:
            if self._view is not None and self._view is not before:
                raise ConversationOperationConflict("会话提交位置已改变")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._publication(reader=False), self.path.open("a+b", buffering=0) as out:
                stat = os.fstat(out.fileno())
                identity = (stat.st_dev, stat.st_ino)
                if self._identity not in (None, identity) or stat.st_size < self._offset:
                    raise ConversationOperationConflict("会话日志写入位置已改变")
                # The writer lease covers refresh through fsync. Only a torn tail may remain.
                if stat.st_size != self._offset:
                    out.seek(self._offset)
                    if b"\n" in out.read():
                        raise ConversationOperationConflict("会话日志出现额外提交")
                    out.truncate(self._offset)
                try:
                    if out.write(encoded) != len(encoded):
                        raise OSError("会话日志未完整写入")
                    os.fsync(out.fileno())
                except BaseException:
                    out.truncate(self._offset)
                    os.fsync(out.fileno())
                    raise
                self._identity = identity
                self._offset += len(encoded)
                self._view = after


class JsonlSessionLogs:
    """Deployment-local handles. Look up unfamiliar turn ids from the durable logs."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self._handles: dict[str, SessionLog] = {}
        self._turns: dict[TurnId, Scope] = {}
        self._lock = Lock()

    def open_writer(self, principal: AuthenticatedPrincipal, session_id: SessionId):
        key = session_lock_key(principal, session_id)
        path = self.root / "sessions" / canonical_digest((principal.tenant_id, principal.user_id, session_id))
        return exclusive_run_lock(f"{self.root}:session:{key}", path / ".writer.lock")

    def exclusive_run(self, run_ref: str):
        validate_turn_ref(run_ref)
        return exclusive_run_lock(f"{self.root}:turn:{run_ref}", self.root / run_ref / ".writer.lock")

    def cursor_secret(self) -> bytes:
        secret_path = self.root / "cursor.key"
        with self.guard(("cursor",)):
            if not secret_path.exists():
                with secret_path.open("xb") as out:
                    out.write(os.urandom(32))
                    out.flush()
                    os.fsync(out.fileno())
            secret = secret_path.read_bytes()
        if len(secret) != 32:
            raise ValueError("无效的会话游标密钥")
        return secret

    def _handle(self, key: str) -> SessionLog:
        with self._lock:
            if key not in self._handles:
                self._handles[key] = SessionLog(self.root / "sessions" / key / "events.jsonl")
            return self._handles[key]

    def _remember(self, view: SessionView) -> None:
        with self._lock:
            for turn_id in view.turns:
                if self._turns.setdefault(turn_id, view.scope) != view.scope:
                    raise ConversationOperationConflict("重复的跨会话轮次标识")

    def view(self, scope: Scope) -> SessionView:
        view = self._handle(canonical_digest(scope)).read()
        if view is None:
            return SessionView(scope)
        if view.scope != scope:
            raise ConversationOperationConflict("会话日志作用域不符")
        return view

    def scan(self) -> Iterator[SessionView]:
        for path in sorted((self.root / "sessions").glob("*/events.jsonl")):
            view = self._handle(path.parent.name).read()
            if view is not None:
                self._remember(view)
                yield view

    def owner(self, turn_id: TurnId) -> Scope | None:
        with self._lock:
            known = self._turns.get(turn_id)
        if known is not None:
            return known
        return next((v.scope for v in self.scan() if turn_id in v.turns), None)

    @contextmanager
    def guard(self, keys: tuple[str, ...]) -> Iterator[None]:
        with ExitStack() as stack:
            for key in sorted(set(keys)):
                if not key.isalnum():
                    raise ValueError("无效的会话锁标识")
                path = self.root / "locks" / (key + ".lock")
                stack.enter_context(exclusive_run_lock(os.path.normcase(str(path)), path, blocking=True))
            yield

    def publish(self, view: SessionView, frame: Frame, live: dict[TurnId, InteractionTrace]) -> None:
        for trace in frame.starts:
            if self.owner(trace.turn_id) is not None:
                raise ConversationOperationConflict("轮次已经登记")
        self._handle(canonical_digest(view.scope)).append(view, frame, live)
        if frame.starts:
            self._remember(self.view(view.scope))
