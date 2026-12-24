"""Immutable root-session identity and idempotent creation in one storage transaction."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Annotated, Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from personal_agent.application.conversation.errors import (
    ConversationInputError,
    ConversationOperationConflict,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId
from personal_agent.kernel.contracts.tool import AgentPreset, PluginName

from .commits import SessionCreated, scope_key

if TYPE_CHECKING:
    from .transactions import SessionTransactions

RequestId = Annotated[str, Field(min_length=1, max_length=200)]
CreationSource = Literal["web", "cli", "feishu"]


class SessionHeader(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    principal: AuthenticatedPrincipal
    session_id: SessionId
    agent_preset: AgentPreset
    created_at: AwareDatetime


class SessionCreation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source: CreationSource
    request_id: RequestId
    fingerprint: str
    header: SessionHeader


def web_session_id(principal: AuthenticatedPrincipal, request_id: RequestId) -> SessionId:
    """A deployment can bind an isolated workspace before the Web host starts."""
    identity = canonical_digest(("web", principal.tenant_id, principal.user_id, request_id))
    return f"session_{identity[:32]}"


class SessionIdentities:
    """Resolve creation retries before selecting the deployment's current default preset."""

    def __init__(self, store: "SessionTransactions", select: Callable[[str | None], AgentPreset]) -> None:
        self._store = store
        self._select = select

    def create(
        self,
        principal: AuthenticatedPrincipal,
        source: CreationSource,
        request_id: RequestId,
        *,
        preset: PluginName | None = None,
        named: SessionId | None = None,
    ) -> SessionHeader:
        if named is not None and (source == "web" or not named or named.startswith("child_")):
            raise ConversationInputError("无效的主会话标识")
        fingerprint = canonical_digest((named, preset))
        session_id = (
            web_session_id(principal, request_id) if source == "web" else named or f"session_{uuid4().hex}"
        )
        request = canonical_digest(("create", principal.tenant_id, principal.user_id, source, request_id))
        with self._store.transaction(write=True, scope=scope_key(principal, session_id), guards=(request,)) as tx:
            previous = tx.creation(principal, source, request_id)
            if previous is not None:
                if previous.fingerprint != fingerprint:
                    raise ConversationOperationConflict("会话创建请求号已用于不同参数")
                return previous.header
            if tx.header(principal, session_id) is not None:
                raise ConversationOperationConflict("会话已存在")
            header = SessionHeader(
                principal=principal,
                session_id=session_id,
                created_at=datetime.now(UTC),
                agent_preset=self._select(preset),
            )
            tx.insert_session(
                SessionCreation(source=source, request_id=request_id, fingerprint=fingerprint, header=header)
            )
            tx.session(scope_key(principal, session_id)).append(SessionCreated())
            return header
