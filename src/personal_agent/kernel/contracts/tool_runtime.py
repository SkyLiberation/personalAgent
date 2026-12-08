"""Tool-execution boundary contracts: audit sink and gateway context.

Pure structural types (Protocols + a frozen dataclass) shared between the infra
layer (which implements ``ToolAuditSink`` over Postgres) and
the governance layer (``ToolGateway``, which depends on them). Kept in the kernel
so infra never has to import the tools/governance packages to satisfy a type.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from personal_agent.kernel.contracts.tool import ToolAuditCall, ToolBindingIdentity, ToolExecutionAttempt, ToolInvocationEvent
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin, ToolInvocationOrigin
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.resource import ResourceRef


def accepted_tool_request_digest(
    *,
    execution_scope: ExecutionScope,
    action_id: str,
    tool_name: str,
    arguments: BaseModel,
) -> str:
    envelope = {
        "execution_scope": execution_scope.model_dump(mode="json"),
        "action_id": action_id,
        "tool_name": tool_name,
        "arguments": arguments.model_dump(mode="json"),
    }
    body = json.dumps(
        envelope,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return sha256(body.encode("utf-8")).hexdigest()


class ToolAuditSink(Protocol):
    def begin_call(self, call: ToolAuditCall) -> int: ...

    def enter_attempt(self, audit_id: int, attempt: ToolExecutionAttempt) -> None: ...

    def exit_attempt(self, audit_id: int, attempt: ToolExecutionAttempt) -> None: ...

    def finish_call(self, audit_id: int, event: ToolInvocationEvent) -> None: ...


@dataclass(frozen=True, slots=True)
class ToolGatewayContext:
    execution_scope: ExecutionScope
    execution_mode: str
    tool_call_id: str
    origin: ToolInvocationOrigin
    source_platform: str | None = None
    react_allowed_tools: frozenset[str] = frozenset()
    allowed_resource_refs: tuple[ResourceRef, ...] = ()
    accepted_request_digest: str | None = None
    # Process-local perf_counter deadline, never a persistence field.
    deadline: float | None = None
    attempt_id: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.origin, ModelToolOrigin) and self.execution_scope.turn_id is None:
            raise ValueError("model tool invocation requires a turn-bound execution scope")


class ApprovedToolDispatch(BaseModel):
    """An execution owner's authorization for one exact dispatch."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    command_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    scope: ExecutionScope
    origin: ModelToolOrigin
    tool_call_id: str
    tool_name: str
    binding: ToolBindingIdentity
    arguments_digest: str
    policy_digest: str

    def matches(self, name: str, binding: ToolBindingIdentity, arguments: dict[str, Any],
                context: ToolGatewayContext) -> bool:
        return (context.execution_mode == "direct" and context.source_platform == "web"
                and self.scope == context.execution_scope and self.origin == context.origin
                and self.tool_call_id == context.tool_call_id and self.tool_name == name
                and binding.accepts_recorded(self.binding)
                and self.arguments_digest == canonical_digest(arguments))


__all__ = [
    "accepted_tool_request_digest",
    "ApprovedToolDispatch",
    "ToolAuditSink",
    "ToolGatewayContext",
]
