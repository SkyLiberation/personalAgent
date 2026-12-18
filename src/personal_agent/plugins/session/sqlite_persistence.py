"""Default session persistence plugin. Own the database and response-original layout together."""

from personal_agent.infra.storage.model_invocation_originals import (
    FileModelInvocationOriginals,
)
from personal_agent.infra.storage.sqlite_conversation_journal import (
    SqliteSessionPersistence,
)
from personal_agent.infra.storage.sqlite_projection_cache import SqliteProjectionCache
from personal_agent.infra.storage.sqlite_session_inputs import SqliteSessionInputs
from personal_agent.infra.storage.sqlite_session_observation import SqliteRecordSink
from personal_agent.infra.storage.sqlite_session_steps import (
    SqlitePlanModeStore,
    SqliteStepReservations,
)
from personal_agent.kernel.config import Settings
from personal_agent.plugins.core.session_data.commits import CommitCodec
from personal_agent.plugins.core.session_data.plugin import SessionBackend


def sqlite_persistence(settings: Settings, codec: CommitCodec) -> SessionBackend:
    root = settings.data_dir / "conversation_journal"
    store = SqliteSessionPersistence(root, codec)
    return SessionBackend(
        journal=store, inputs=SqliteSessionInputs(store), plans=SqlitePlanModeStore(store),
        steps=SqliteStepReservations(store), observations=store.observation,
        projection_cache=SqliteProjectionCache(root),
        records=SqliteRecordSink(store.observation, store.readonly), tasks=store.task_outcomes,
        sandbox=store.session_sandbox_store(), goals=store.session_goal_store,
        originals=FileModelInvocationOriginals(root),
    )
