"""Read-only entry point for offline consumers."""

from collections.abc import Iterator
from pathlib import Path

from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.kernel.contracts.scope import SessionId

from personal_agent.plugins.core.session_data.persisted.reader import SessionReader

from .log import JsonlSessionLogs


class JsonlSessionReader(SessionReader):
    def __init__(self, root: Path) -> None:
        super().__init__(JsonlSessionLogs(root))

    def traces(self, *, exclude_session: SessionId | None = None) -> Iterator[InteractionTrace]:
        for view in self.logs.scan():
            if view.scope[2] != exclude_session:
                for turn in view.turns.values():
                    yield turn.latest
