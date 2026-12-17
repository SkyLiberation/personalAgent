"""Bind the durable session journal and its model originals once per deployment."""

from pathlib import Path

from dishka import AnyOf

from personal_agent.application.conversation.journal import InMemoryInteractionJournal
from personal_agent.application.conversation.model_invocations import ModelInvocationOriginals
from personal_agent.application.conversation.observation.lifecycle_reader import LifecycleSource
from personal_agent.application.conversation.observation.session_observation import ObservationCursors, SessionObservationPort
from personal_agent.application.conversation.observation.task_outcome import TaskOutcomeReader
from personal_agent.application.conversation.ports import ConversationRevisionStore
from personal_agent.application.conversation.session_model import SessionModelPort
from personal_agent.infra.storage.model_invocation_originals import FileModelInvocationOriginals
from personal_agent.infra.storage.sqlite_conversation_journal import SqliteInteractionJournal
from personal_agent.kernel.config import Settings


def _directory(settings: Settings) -> Path:
    return settings.data_dir / "conversation_journal"


def session_data(
    settings: Settings,
) -> AnyOf[SqliteInteractionJournal, InMemoryInteractionJournal, ConversationRevisionStore, SessionModelPort]:
    return SqliteInteractionJournal(_directory(settings))


def model_originals(settings: Settings) -> ModelInvocationOriginals:
    return FileModelInvocationOriginals(_directory(settings))


def session_readers(journal: SqliteInteractionJournal) -> AnyOf[SessionObservationPort, LifecycleSource]:
    return journal.observation


def observation_cursors(journal: SqliteInteractionJournal) -> ObservationCursors:
    return journal.observation.cursors


def task_reader(journal: SqliteInteractionJournal) -> TaskOutcomeReader:
    return journal.task_outcomes
