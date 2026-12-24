"""Default session persistence plugin. Own the logs and response-original layout together."""

from personal_agent.kernel.config import Settings
from personal_agent.orchestration.plugin_api import Plugin
from personal_agent.plugins.core.session_data.commits import CommitCodec
from personal_agent.plugins.core.session_data.persisted.persistence import (
    PersistedSessions,
)
from personal_agent.plugins.core.session_data.plugin import SessionBackend

from .infra.log import JsonlSessionLogs
from .infra.model_originals import FileModelInvocationOriginals
from .infra.projection_cache import FileProjectionCache


def create_session_backend(settings: Settings, codec: CommitCodec) -> SessionBackend:
    root = settings.data_dir / "conversation_journal"
    logs = JsonlSessionLogs(root)
    store = PersistedSessions(logs, codec, logs.cursor_secret())
    return SessionBackend(
        storage=store,
        observations=store.observation,
        tasks=store.task_outcomes,
        projection_cache=FileProjectionCache(logs),
        sandbox=store.session_sandbox_store(),
        goals=store.session_goal_store,
        originals=FileModelInvocationOriginals(root),
    )


PLUGIN = Plugin(host_services=(create_session_backend,))
