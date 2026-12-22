from __future__ import annotations

from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_serializer,
    model_validator,
)

from personal_agent.kernel.contracts.background import CompletionNotice, DeferredWorkRef
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.tool_result import ToolResultView

from .injected_context import InjectedContext
from personal_agent.kernel.contracts.mcp import MCPLoadReceipt
from .skills import LOAD_SKILL_CAPABILITY, LoadedSkillIdentity, PublishedSkillScripts
from .todo import TodoItemRef


AGENT_ACTIVATION_TOOLS = frozenset({"start_agent", "start_role_agent", "send_to_agent"})


class ToolRejection(BaseModel):
    """A recorded execution boundary, with the exact calls affected there."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    phase: Literal["before_dispatch", "after_result"]
    scope: Literal["call", "batch"]
    call_ids: tuple[str, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_call_scope(self) -> "ToolRejection":
        if len(set(self.call_ids)) != len(self.call_ids) or (self.scope == "call" and len(self.call_ids) != 1):
            raise ValueError("rejection has conflicting call scope")
        if self.phase == "after_result" and self.scope != "call":
            raise ValueError("a rejected result belongs to one call")
        return self


class ActionObservation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evidence_eligible: bool = True
    # Review timing uses the sealed branch used for execution, even if its grant later changes.
    planning_safe_at_dispatch: bool = False

    @model_serializer(mode="wrap")
    def serialize_evidence_boundary(self, handler):
        serialized = handler(self)
        if self.evidence_eligible:
            serialized.pop("evidence_eligible", None)
        if not self.planning_safe_at_dispatch:
            serialized.pop("planning_safe_at_dispatch", None)
        if self.skill_scripts is None:
            serialized.pop("skill_scripts", None)
        if self.mcp_load_receipt is None:
            serialized.pop("mcp_load_receipt", None)
        if self.result_view is None:
            serialized.pop("result_view", None)
        if self.consumed_notice is None:
            serialized.pop("consumed_notice", None)
        if self.deferred_notice is None:
            serialized.pop("deferred_notice", None)
        if self.injected_context is None:
            serialized.pop("injected_context", None)
        if self.tool_rejection is None:
            serialized.pop("tool_rejection", None)
        return serialized
    kind: Literal[
        "context_evidence",
        "tool_result",
        "agent_status",
        "agent_artifact",
    ]
    action_id: str
    capability_id: str
    status: Literal["succeeded", "failed", "running", "cancelled", "unknown"]
    payload: dict[str, Any] = Field(default_factory=dict)
    result_view: ToolResultView | None = None
    tool_rejection: ToolRejection | None = None
    deferred_notice: CompletionNotice | None = None
    injected_context: InjectedContext | None = None
    consumed_notice: CompletionNotice | None = None
    skill_scripts: PublishedSkillScripts | None = None
    mcp_load_receipt: MCPLoadReceipt | None = None
    todo_item: TodoItemRef | None = None
    execution_request_digest: str | None = Field(
        default=None,
        min_length=64,
        max_length=64,
        description=(
            "Digest of the tool arguments, or of the exact accepted request for a pre-dispatch cancellation."
        ),
    )

    @property
    def activation(self) -> DeferredWorkRef | None:
        if self.status != "succeeded" or self.capability_id not in AGENT_ACTIVATION_TOOLS:
            return None
        data = self.payload.get("data")
        if not isinstance(data, dict) or "activation_ref" not in data:
            # A message can be delivered directly to an active member.
            return None
        ref = DeferredWorkRef.model_validate(data["activation_ref"])
        if ref.kind != "activation":
            raise ValueError("委派回执必须引用子任务激活")
        return ref

    @property
    def loaded_skill(self) -> LoadedSkillIdentity | None:
        if self.capability_id != LOAD_SKILL_CAPABILITY or self.status != "succeeded":
            return None
        if self.kind != "tool_result" or self.payload.get("ok") is not True:
            raise ValueError("A successful skill load requires a successful tool receipt")
        data = self.payload.get("data")
        retrieval = self.payload.get("retrieval")
        if retrieval is None:
            return LoadedSkillIdentity.model_validate(data)
        if not isinstance(retrieval, dict):
            raise ValueError("An offloaded skill load requires retrieval metadata")

        reference = retrieval.get("resource_ref")
        unavailable = retrieval.get("unavailable_reason")
        if reference is not None and unavailable is None:
            ResourceRef.model_validate(reference)
        elif reference is not None or not isinstance(unavailable, str) or not unavailable:
            raise ValueError("An offloaded skill load requires an original reference or an unavailable reason")
        return LoadedSkillIdentity.model_validate(data)

    @model_validator(mode="after")
    def validate_skill_receipt(self) -> "ActionObservation":
        identity = self.loaded_skill
        if self.skill_scripts is not None and identity is None:
            raise ValueError("Skill scripts require a successful skill load")
        return self

    @model_validator(mode="after")
    def validate_mcp_load_receipt(self) -> "ActionObservation":
        receipt = self.mcp_load_receipt
        if receipt is not None and (
            self.kind != "tool_result" or self.status != "succeeded" or receipt.loader_name != self.capability_id
        ):
            raise ValueError("An MCP selection belongs to the successful loader result")
        return self
