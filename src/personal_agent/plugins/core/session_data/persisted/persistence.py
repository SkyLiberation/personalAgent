"""One session writer per scope. Flush before publishing observations and releasing subscriptions."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from personal_agent.application.conversation.session_events import TurnSubscriptions
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId
from personal_agent.plugins.core.session_data.commits import CommitCodec, Scope
from personal_agent.plugins.core.session_data.storage import InteractionKind

from .facts import SessionTransaction
from .goal import SessionGoals
from .logs import SessionLogs
from .observation import SessionObservation
from .reader import SessionReader
from .sandbox import SessionSandboxStore
from .task_outcome import SessionTaskOutcomeReader


class PersistedSessions:
    def __init__(self, logs: SessionLogs, codec: CommitCodec, secret: bytes) -> None:
        self.subscriptions = TurnSubscriptions()
        self._codec = codec
        self.readonly = SessionReader(logs)
        self.observation = SessionObservation(self.readonly, codec, secret)
        self.task_outcomes = SessionTaskOutcomeReader(self.readonly)

    def session_sandbox_store(self) -> SessionSandboxStore:
        return SessionSandboxStore(self)

    def session_goal_store(self) -> SessionGoals:
        return SessionGoals(self)

    def ready_model_retry_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId], ...]:
        now = datetime.now(UTC).timestamp()
        ready = [
            (min(v.retries.values()), v)
            for v in self.readonly.logs.scan()
            if v.retries and min(v.retries.values()) <= now
        ]
        return tuple((v.principal, v.scope[2]) for _, v in sorted(ready, key=lambda pair: pair[0]))

    def waiting_interaction_sessions(self) -> tuple[tuple[AuthenticatedPrincipal, SessionId, InteractionKind], ...]:
        return tuple(
            (v.principal, v.scope[2], kind) for v in self.readonly.logs.scan() for kind in v.interactions.values()
        )

    def open_writer(self, principal: AuthenticatedPrincipal, session_id: SessionId):
        return self.readonly.logs.open_writer(principal, session_id)

    def exclusive_run(self, run_ref: str):
        return self.readonly.logs.exclusive_run(run_ref)

    @contextmanager
    def transaction(
        self, *, write: bool, scope: Scope | None = None, guards: tuple[str, ...] = ()
    ) -> Iterator[SessionTransaction]:
        if write and scope is None:
            raise ValueError("写入必须指定会话")
        logs = self.readonly.logs
        keys = (*guards, canonical_digest(scope)) if write else ()
        with logs.guard(keys):
            tx = SessionTransaction(self.readonly, scope, write=write)
            try:
                yield tx
            finally:
                batch = tx.batch.seal()
            if batch:
                tx.frame.commit = self._codec.pack(batch[1])
            if write and not tx.frame.empty():
                logs.publish(tx.view, tx.frame, tx.live)
        for finished in tx.finished:
            self.subscriptions.release(finished)
        if batch:
            self.observation.notify(batch[0])
