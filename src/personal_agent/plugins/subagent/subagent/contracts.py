"""Persistent child identity, task-bound activations and the execution store port."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from personal_agent.kernel.contracts.agent import (
    AgentBindingRef,
    AgentGatewayContext,
    AgentProtocol,
    SubagentProfile,
)
from personal_agent.kernel.contracts.background import (
    CompletionNotice,
    DeferredOutput,
    DeferredWorkRef,
    ParentTaskBinding,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.resource import (
    ResourceRef,
)
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool import AgentPreset


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ChildRole(_Record):
    """The parent's proposed specialization, immutable for this local child."""

    persona: str = Field(pattern=r"\S", max_length=2000)
    tools: tuple[str, ...]

    @field_validator("tools")
    @classmethod
    def validate_tools(cls, names: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(names)) != len(names) or any(not name or name.strip() != name for name in names):
            raise ValueError("角色工具必须使用不重复的非空注册名")
        return names


class ChildSession(_Record):
    child_ref: str
    creator: ParentTaskBinding
    provider: str = Field(min_length=1)
    profile: str
    protocol: AgentProtocol
    agent_preset: AgentPreset | None
    agent_binding_ref: AgentBindingRef | None
    role: ChildRole | None = None
    output_paths: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_binding(self) -> "ChildSession":
        if self.protocol == "local":
            if self.agent_preset is None or self.agent_binding_ref is not None:
                raise ValueError("本地子会话须绑定预设")
            if self.role and any(not self.agent_preset.tools.allows_name(name) for name in self.role.tools):
                raise ValueError("角色工具超出基础预设范围")
        elif self.role is not None or self.agent_binding_ref is None or self.agent_preset is not None:
            raise ValueError("外部子会话须绑定提供方")
        return self

    def require_owner(self, parent: ParentTaskBinding) -> None:
        creator = self.creator
        if (creator.principal, creator.session_id) != (parent.principal, parent.session_id):
            raise PermissionError("子会话不属于当前主体和根会话")

    def require_current(self, profile: SubagentProfile, preset: AgentPreset | None) -> None:
        if self.profile != profile.agent_id or self.protocol != profile.protocol or self.agent_preset != preset:
            raise PermissionError("子会话的预设或协议已改变，请重新派工。")
        if self.protocol != "local" and self.agent_binding_ref != profile.binding_ref:
            raise PermissionError("外部成员的提供方绑定已变化。")


class ChildActivation(_Record):
    id: str
    action_id: str
    session: ChildSession
    parent: ParentTaskBinding
    message: str
    input_refs: tuple[ResourceRef, ...]
    source_platform: str
    deadline: datetime
    time_budget_seconds: int

    @property
    def activation_ref(self) -> DeferredWorkRef:
        return DeferredWorkRef(kind="activation", id=self.id)

    @property
    def child_ref(self) -> str:
        return self.session.child_ref

    @model_validator(mode="after")
    def same_root(self) -> "ChildActivation":
        self.session.require_owner(self.parent)
        if self.id != activation_id(self.parent, self.action_id):
            raise ValueError("激活标识与父任务和原调用不一致")
        if self.parent != self.session.creator and (self.output_paths or self.session.protocol != "local"):
            raise ValueError("外部运行和写入授权仅属于原任务")
        return self

    @property
    def profile(self) -> str:
        return self.session.profile

    @property
    def output_paths(self) -> tuple[str, ...]:
        return self.session.output_paths


@dataclass(frozen=True, slots=True)
class AcceptedActivation:
    child_ref: str
    activation_ref: DeferredWorkRef


class ChildAdmissionUnknown(RuntimeError):
    """The original intent may have committed before its acknowledgement failed."""


class ActivationResult(_Record):
    status: Literal["succeeded", "failed", "timed_out", "cancelled", "unknown", "blocked"]
    summary: str = Field(default="", max_length=24_000)
    resource_refs: tuple[ResourceRef, ...] = ()
    outputs: tuple[DeferredOutput, ...] = ()


@dataclass(frozen=True, slots=True)
class ActivationLease:
    activation: ChildActivation
    version: int


@dataclass(frozen=True, slots=True)
class PendingChildDelivery:
    activation: ChildActivation
    result: ActivationResult
    sequence: int

    @property
    def notice(self) -> CompletionNotice:
        return CompletionNotice(
            work=self.activation.activation_ref,
            parent=self.activation.parent,
            status=self.result.status,
            summary=self.result.summary,
            resource_refs=self.result.resource_refs,
            outputs=self.result.outputs,
            source_order=self.sequence,
        )


class ActivationStore(Protocol):
    def has_pending_work(self) -> bool: ...

    def members(self, parent: ParentTaskBinding) -> tuple[ChildSession, ...]: ...

    def interrupt(self, parent: ParentTaskBinding, child_ref: str) -> bool: ...

    def stopping(self, activation: ChildActivation) -> bool: ...

    def admit(
        self,
        activation: ChildActivation,
        *,
        start: bool,
        intent_digest: str,
        reserve: Callable[[ChildActivation], None] | None,
    ) -> AcceptedActivation: ...

    def recover_admissions(self, reserve: Callable[[ChildActivation], None] | None) -> None: ...

    def require_child(self, parent: ParentTaskBinding, child_ref: str) -> ChildSession: ...

    def close(self, parent: ParentTaskBinding, child_ref: str) -> None: ...

    def claim(self, *, lease_seconds: float) -> ActivationLease | None: ...

    def renew(self, lease: ActivationLease, *, lease_seconds: float) -> bool: ...

    def postpone(self, lease: ActivationLease, *, delay_seconds: float) -> None: ...

    def finish(self, lease: ActivationLease, result: ActivationResult) -> None: ...

    def pending_deliveries(self, *, limit: int) -> tuple[PendingChildDelivery, ...]: ...

    def acknowledge_delivery(self, activation_id: str) -> None: ...


def activation_id(parent: ParentTaskBinding, action_id: str) -> str:
    return f"arun_{action_key(parent, action_id)[:32]}"


def action_key(parent: ParentTaskBinding, action_id: str) -> str:
    return canonical_digest({"parent": parent.model_dump(mode="json"), "action": action_id})


def gateway_context(activation: ChildActivation) -> AgentGatewayContext:
    parent = activation.parent
    return AgentGatewayContext(
        execution_scope=ExecutionScope(
            principal=parent.principal,
            session_id=parent.session_id,
            turn_id=parent.turn_id,
            task_id=activation.action_id,
        ),
        source_platform=activation.source_platform,
    )


def unstarted_result(*, closed: bool) -> ActivationResult:
    return ActivationResult(
        status="cancelled" if closed else "timed_out",
        summary="子任务在派发前被关闭。" if closed else "子任务在派发前已超过期限。",
    )
