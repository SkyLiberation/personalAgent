"""Coordinate durable activation leases. Execution semantics belong to the selected provider."""

import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Lock

from personal_agent.application.conversation.deferred_authorization import (
    DeferredWorkAuthorization,
)
from personal_agent.kernel.config import Settings
from personal_agent.plugins.core.session_data.deferred_journal import (
    DeferredConversationJournal,
)

from .contracts import ActivationLease, ActivationResult, ActivationStore
from .projections import Reported
from .provider import Attempt, ProviderRegistry
from .runtime import SubagentRuntime

_LOGGER = logging.getLogger(__name__)


class SubagentScheduler:
    def __init__(
        self,
        settings: Settings,
        store: ActivationStore,
        registry: ProviderRegistry,
        runtime: SubagentRuntime,
        journal: DeferredConversationJournal,
        authorization: DeferredWorkAuthorization,
        submitted: Callable[[str], bool],
    ) -> None:
        self._store = store
        self._registry = registry
        self._reserve = runtime.reserve
        self._enqueue = journal.enqueue
        self._parent_closed = authorization.parent_closed
        self._submitted = submitted
        self._max_workers = settings.deferred_work.max_active_agents
        self._lease_seconds = 10.0
        self._poll_seconds = 0.5
        self._pool = ThreadPoolExecutor(max_workers=self._max_workers, thread_name_prefix="child-agent")
        self._active: dict[Future[None], ActivationLease] = {}
        self._lock = Lock()
        self._stopping = False

    def pump(self) -> int:
        """Renew active leases, dispatch available work, and replay result deliveries."""
        with self._lock:
            if self._stopping:
                return 0
            for future, lease in tuple(self._active.items()):
                if not future.done():
                    self._store.renew(lease, lease_seconds=self._lease_seconds)
                    continue
                del self._active[future]
                if (error := future.exception()) is not None:
                    _LOGGER.error(
                        "Child activation %s could not commit; its lease can be recovered",
                        lease.activation.id,
                        exc_info=error,
                    )
            started = 0
            self._store.recover_admissions(self._reserve)
            for _ in range(self._max_workers - len(self._active)):
                lease = self._store.claim(lease_seconds=self._lease_seconds)
                if lease is None:
                    break
                self._active[self._pool.submit(self._advance, lease)] = lease
                started += 1
            return started + self._deliver()

    def shutdown(self) -> None:
        with self._lock:
            self._stopping = True
        self._pool.shutdown(wait=True)

    def _advance(self, lease: ActivationLease) -> None:
        activation = lease.activation
        closed = self._store.stopping(activation) or self._parent_closed(activation.parent)
        attempt = Attempt(
            lease,
            closed,
            datetime.now(UTC) >= activation.deadline,
            lambda: self._store.renew(lease, lease_seconds=self._lease_seconds),
        )
        try:
            provider = self._registry.authorize(activation)
            result = provider.advance(attempt)
        except PermissionError as exc:
            if activation.session.agent_binding_ref and self._submitted(activation.id):
                result = ActivationResult(status="unknown", summary=f"{exc} 无法确认原外部任务的最终状态。")
            else:
                result = ActivationResult(status="blocked", summary=str(exc))
        if result is None:
            self._store.postpone(lease, delay_seconds=self._poll_seconds)
        else:
            self._store.finish(lease, result)

    def _deliver(self) -> int:
        delivered = 0
        for item in self._store.pending_deliveries(limit=32):
            try:
                self._enqueue(item.notice, record=Reported.of(item))
                self._store.acknowledge_delivery(item.activation.id)
            except Exception:
                _LOGGER.exception("Child activation %s could not deliver its result", item.activation.id)
            else:
                delivered += 1
        return delivered
