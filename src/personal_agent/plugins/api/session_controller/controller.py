"""Public Web session operations. No driver or storage lookup at the call site."""

from dataclasses import dataclass

from .inputs import SessionInputController
from .lifecycle import SessionLifecycle
from .observation import SessionObserver
from .queries import SessionQueries
from .turns import TurnController


@dataclass(frozen=True, slots=True)
class SessionController:
    lifecycle: SessionLifecycle
    queries: SessionQueries
    inputs: SessionInputController
    turns: TurnController
    observation: SessionObserver
