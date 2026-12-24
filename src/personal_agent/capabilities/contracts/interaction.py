from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool import (
    ConversationToolGroup,
    ToolBindingIdentity,
    ToolConcurrency,
    ToolLoading,
)
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.contracts.tool_result import ToolResultContract


@dataclass(frozen=True, slots=True)
class InteractionToolCall:
    """One model call, always tied to its declared binding and execution scope."""

    name: str
    arguments: dict[str, Any]
    binding: ToolBindingIdentity
    scope: ExecutionScope
    origin: ModelToolOrigin
    source_platform: str
    deadline: float | None = None

    @property
    def call_id(self) -> str:
        if not self.scope.task_id:
            raise ValueError("interaction requires a tool call identity")
        return self.scope.task_id


@dataclass(frozen=True, slots=True)
class InteractionToolResult:
    payload: dict[str, Any]
    contract: ToolResultContract[Any]


class InteractionToolDefinition(BaseModel):
    """Read-only capability facts exposed by a governed tool registry."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    description: str
    input_schema: dict[str, object]
    strict: bool = True
    model_integer_string_fields: tuple[str, ...] = ()
    read_only: bool
    planning_safe: bool
    safely_retryable: bool
    emits_verified_artifact: bool = False
    binding: ToolBindingIdentity
    concurrency: ToolConcurrency
    group: ConversationToolGroup
    tool_loading: ToolLoading | None = None


class InteractionToolCallValidation(BaseModel):
    """Deterministic registry, authorization and schema validation for an interaction call."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["accepted", "capability_missing", "invalid_arguments", "permission_denied", "require_confirmation"]
    message: str = ""
    policy_digest: str | None = None


__all__ = ["InteractionToolCall", "InteractionToolCallValidation", "InteractionToolDefinition", "InteractionToolResult"]
