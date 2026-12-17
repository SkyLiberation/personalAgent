"""Entry policy and wake callbacks supplied by the deployment."""

from collections.abc import Callable
from dataclasses import dataclass

from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId


@dataclass(frozen=True, slots=True)
class SessionHost:
    entry_allowed: Callable[[AuthenticatedPrincipal, str], bool]
    preflight_web: Callable[[AuthenticatedPrincipal], None]
    authorize_web: Callable[[AuthenticatedPrincipal], None]
    wake: Callable[[AuthenticatedPrincipal, SessionId], None]
