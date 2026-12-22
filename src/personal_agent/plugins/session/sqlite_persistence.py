"""Default session persistence plugin. Own the database and response-original layout together."""

from personal_agent.infra.storage.model_invocation_originals import (
    FileModelInvocationOriginals,
)
from personal_agent.infra.storage.sqlite_conversation_journal import (
    SqliteSessionPersistence,
)
from personal_agent.infra.storage.sqlite_projection_cache import SqliteProjectionCache
from personal_agent.kernel.config import Settings
from personal_agent.plugins.core.session_data.commits import CommitCodec
from personal_agent.plugins.core.session_data.plugin import SessionBackend


def sqlite_persistence(settings: Settings, codec: CommitCodec) -> SessionBackend:
    root = settings.data_dir / "conversation_journal"
    store = SqliteSessionPersistence(root, codec)
    return SessionBackend(
        storage=store, observations=store.observation, tasks=store.task_outcomes,
        projection_cache=SqliteProjectionCache(root),
        sandbox=store.session_sandbox_store(), goals=store.session_goal_store,
        originals=FileModelInvocationOriginals(root),
    )
