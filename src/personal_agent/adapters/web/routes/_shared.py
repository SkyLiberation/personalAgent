from __future__ import annotations

from fastapi import Request

from personal_agent.adapters.web.auth import WebIdentity
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal


def resolve_principal(request: Request) -> AuthenticatedPrincipal:
    identity: WebIdentity = request.state.web_identity
    return identity.principal


def is_admin(request: Request) -> bool:
    identity: WebIdentity = request.state.web_identity
    return identity.is_admin
