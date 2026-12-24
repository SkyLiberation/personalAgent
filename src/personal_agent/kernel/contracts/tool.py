"""Tool governance/result contracts (pure data, no behavior).

These types are the persistence- and policy-facing schema for tool execution.
They live in the kernel so the infra layer (audit stores) and the governance
layer (policy engine) can share them without importing the tools package. The
behavioral helpers that operate on a LangChain ``BaseTool`` stay in
``personal_agent.tools.base``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator

from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin, ToolInvocationOrigin
from personal_agent.kernel.contracts.tool_result import JSON_TOOL_RESULT, ToolResultContract

if TYPE_CHECKING:
    from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext

RiskLevel = Literal["low", "medium", "high"]
ToolExposure = Literal[
    "public_agent",
    "scoped_agent",
    "workflow_activity",
    "admin",
]
ConversationToolGroup = Literal[
    "bash", "files_and_artifacts", "conversation_control",
    "network", "workspace_changes", "retrieval_experiment",
    "skills", "extensions", "delegation", "agent_teams",
]


class ConversationToolProfile(BaseModel):
    """Deployment selection for the Conversation capability surface."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    enabled_groups: tuple[ConversationToolGroup, ...] | None = None
    allow: tuple[str, ...] | None = None

    @field_validator("allow")
    @classmethod
    def validate_names(cls, names: tuple[str, ...] | None) -> tuple[str, ...] | None:
        if names is not None and (len(set(names)) != len(names) or any(not n or n.strip() != n for n in names)):
            raise ValueError("tool allow-list requires distinct, nonempty canonical names")
        return names

    @field_validator("enabled_groups")
    @classmethod
    def require_conversation_control(
        cls, groups: tuple[ConversationToolGroup, ...] | None,
    ) -> tuple[ConversationToolGroup, ...] | None:
        if groups is not None:
            if "conversation_control" not in groups:
                raise ValueError("an explicit tool profile must enable conversation_control")
            if "agent_teams" in groups and "delegation" not in groups:
                raise ValueError("agent_teams requires local delegation tools")
            if len(set(groups)) != len(groups):
                raise ValueError("conversation tool groups must be unique")
        return groups

    def restrict(self, other: "ConversationToolProfile") -> "ConversationToolProfile":
        groups = self.enabled_groups
        names = self.allow
        return ConversationToolProfile(
            enabled_groups=other.enabled_groups if groups is None else tuple(g for g in groups if other.enables(g)),
            allow=other.allow if names is None else tuple(n for n in names if other.allows_name(n)),
        )

    def enables(self, group: ConversationToolGroup) -> bool:
        return self.enabled_groups is None or group in self.enabled_groups

    @property
    def allows_bash(self) -> bool:
        return self.allows("bash", "bash")

    def allows_name(self, name: str) -> bool:
        return self.allow is None or name in self.allow

    def allows(self, name: str, group: ConversationToolGroup) -> bool:
        return self.enables(group) and self.allows_name(name)


PluginName = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}$")]


class AgentPreset(BaseModel):
    """Complete, immutable agent binding persisted for dispatch and recovery."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    id: PluginName
    plugins: tuple[PluginName, ...]
    children: tuple[PluginName, ...] | None
    external_agents: tuple[PluginName, ...] | None
    config_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    tools: ConversationToolProfile = Field(default_factory=ConversationToolProfile)

    @field_validator("plugins")
    @classmethod
    def unique_plugins(cls, names: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(names)) != len(names):
            raise ValueError("重复的插件名")
        return names


SideEffectType = Literal[
    "none",
    "read_local",
    "read_longterm",
    "write_local",
    "external_network",
    "write_longterm",
    "delete_longterm",
    "send_external",
    "irreversible",
]

# 工具执行错误分类。Gateway 据此决定是否重试，并写入审计。
#   transient     瞬时错误（网络抖动、超时、上游 5xx）—— 可重试
#   invalid_param 参数错误（schema 通过但语义非法）—— 不可重试，应交还规划层修正
#   permission    权限/前置条件不满足（缺 key、无权访问、域名不允许）—— 不可重试
#   unrecoverable 业务确定性失败（资源不存在、已删除）—— 不可重试
ToolErrorKind = Literal[
    "transient", "invalid_param", "permission", "unrecoverable",
    "not_executed", "unknown", "invalid_result", "presentation",
]
ToolBusinessEffect = Literal["read", "write", "may_write"]
ToolConcurrency = Literal["parallel", "exclusive"]
ToolLoading = Literal["eager", "on-demand"]


class ToolError(Exception):
    """附带执行状态分类的工具错误，供 Gateway 决定重试和记录审计。"""

    def __init__(self, message: str, *, kind: ToolErrorKind = "unrecoverable") -> None:
        super().__init__(message)
        self.message = message
        self.kind: ToolErrorKind = kind


@dataclass(frozen=True, slots=True)
class ToolGovernance:
    business_effect: ToolBusinessEffect
    concurrency: ToolConcurrency
    retry_safe: bool
    exposure: ToolExposure = "public_agent"
    risk_level: RiskLevel = "low"
    requires_confirmation: bool = False
    side_effects: tuple[SideEffectType, ...] = ("none",)
    permission_scope: str = "agent:tool"
    rollback_supported: bool = False
    audit_required: bool = True
    timeout_seconds: float | None = 30.0
    max_retries: int = 0
    retry_backoff_seconds: float = 0.2
    rate_limit_per_minute: int | None = None
    # 外部网络工具的来源白名单（域名后缀匹配）。空元组表示该工具不做域名限制。
    allowed_domains: tuple[str, ...] = ()
    # 该工具是否产出可被后续终止提议引用的受管产物（Verification Receipt）。
    # Admission 据此按能力属性筛选，而不是硬编码具体工具名。
    emits_verified_artifact: bool = False

    def __post_init__(self) -> None:
        if self.max_retries < 0 or (self.max_retries and not self.retry_safe):
            raise ValueError("Retry budget requires a retry-safe operation")
        if self.timeout_seconds is not None and self.timeout_seconds <= 0:
            raise ValueError("Tool timeout must be greater than zero")
        if self.retry_backoff_seconds < 0:
            raise ValueError("Tool retry backoff cannot be negative")

    @property
    def planning_safe(self) -> bool:
        return (
            self.business_effect == "read"
            and self.risk_level == "low"
            and not self.requires_confirmation
        )


class ToolBindingIdentity(BaseModel):
    """The frozen operation contract and, for remote tools, its live generation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    operation_id: str = Field(min_length=1)
    branch_id: str = Field(min_length=1)
    definition_digest: str = Field(min_length=1)
    definition_version: str = "1"
    server_id: str | None = None
    remote_name: str | None = None
    generation: str | None = None
    source_instance: str | None = None

    def stable_contract(self) -> ToolBindingIdentity:
        return self.model_copy(update={"generation": None, "source_instance": None})

    def has_same_contract(self, other: ToolBindingIdentity) -> bool:
        return self.stable_contract() == other.stable_contract()

    def accepts_recorded(self, recorded: ToolBindingIdentity) -> bool:
        return self == recorded or (
            self.source_instance is not None and recorded.source_instance is not None
            and self.source_instance != recorded.source_instance and self.has_same_contract(recorded)
        )


ToolArgs = TypeVar("ToolArgs")
ToolResult = TypeVar("ToolResult")


@dataclass(frozen=True, slots=True)
class ToolDefinition(Generic[ToolArgs, ToolResult]):
    """A configured operation whose metadata and executable binding travel together."""

    name: str
    description: str
    input_schema: dict[str, Any]
    governance: ToolGovernance
    binding: ToolBindingIdentity
    validate_arguments: Callable[[dict[str, Any]], ToolArgs]
    execute: Callable[[ToolArgs, ToolGatewayContext], ToolArtifact]
    group: ConversationToolGroup = "extensions"
    strict: bool = True
    model_integer_string_fields: tuple[str, ...] = ()
    result_contract: ToolResultContract[ToolResult] = JSON_TOOL_RESULT
    aliases: tuple[str, ...] = ()
    conversation_only: bool = False
    tool_loading: ToolLoading | None = None
    resource_locator_arg: str | None = None
    approval_visible_arguments: tuple[str, ...] | None = None


class ToolArtifact(BaseModel):
    ok: bool
    data: JsonValue = None
    error: str | None = None
    error_kind: ToolErrorKind | None = None
    evidence: list[Any] = Field(default_factory=list)
    dispatch_settled: bool = True


class ToolAuditCall(BaseModel):
    """Scope and executable binding known before the executor can be entered."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: str | None = None
    turn_id: str | None = None
    run_id: str | None = None
    user_id: str | None = None
    tool_name: str
    binding: ToolBindingIdentity
    tool_call_id: str
    origin: ToolInvocationOrigin
    execution_mode: str

    @model_validator(mode="after")
    def require_model_origin_scope(self) -> ToolAuditCall:
        if isinstance(self.origin, ModelToolOrigin) and not (
            self.user_id and self.session_id and self.turn_id
        ):
            raise ValueError("model tool audit requires principal, session, and turn identities")
        return self


class ToolCallerTimeout(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    stopped_at: datetime
    attempt_id: str | None


class ToolInvocationEvent(ToolAuditCall):
    input: dict[str, Any]
    output: ToolArtifact
    output_ref: ResourceRef | None = Field(default=None, exclude_if=lambda value: value is None)
    artifact_ok: bool | None = None
    error: str | None = None
    error_kind: ToolErrorKind | None = None
    evidence: list[Any] = Field(default_factory=list)
    confirmed: bool = False
    latency_ms: float | None = None
    langsmith_run_id: str | None = None
    timed_out: bool = False
    caller_timeout: ToolCallerTimeout | None = None
    rate_limited: bool = False
    result_validation_error: str | None = None
    risk_level: RiskLevel
    exposure: ToolExposure = "public_agent"
    requires_confirmation: bool
    side_effects: list[SideEffectType]
    business_effect: ToolBusinessEffect
    concurrency: ToolConcurrency
    retry_safe: bool
    permission_scope: str
    side_effect_id: str | None = None
    idempotency_key_required: bool = False
    rollback_supported: bool = False
    audit_required: bool = True
    timeout_seconds: float | None = None
    max_retries: int = 0
    rate_limit_per_minute: int | None = None


class ToolExecutionAttempt(BaseModel):
    """One worker entry. The caller may stop waiting independently of its exit."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    attempt_id: str = Field(min_length=1)
    entered_at: datetime
    exited_at: datetime | None = None
    duration_ms: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    outcome: Literal["succeeded", "failed"] | None = None
    error_kind: ToolErrorKind | None = None
    caller_timed_out_at: datetime | None = None

    @model_validator(mode="after")
    def require_complete_exit(self) -> ToolExecutionAttempt:
        if (self.exited_at is None) != (self.duration_ms is None) or (self.exited_at is None) != (self.outcome is None):
            raise ValueError("tool attempt exit requires an outcome and measured duration")
        if self.error_kind is not None and self.outcome != "failed":
            raise ValueError("tool attempt error requires a failed exit")
        return self


class ToolAuditSummary(BaseModel):
    """Allowlisted execution facts safe to read for an authorized model step."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    audit_id: int
    origin: ToolInvocationOrigin
    tool_call_id: str
    tool_name: str
    binding: ToolBindingIdentity
    physical_attempts: tuple[ToolExecutionAttempt, ...]
    latency_ms: float | None
    timed_out: bool
    caller_timeout: ToolCallerTimeout | None
    rate_limited: bool
    artifact_ok: bool | None
    error_kind: ToolErrorKind | None
    result_validation_failed: bool

    @property
    def invocation_id(self) -> str | None:
        return self.origin.invocation_id if isinstance(self.origin, ModelToolOrigin) else None

    @property
    def attempts(self) -> int:
        return len(self.physical_attempts)

    @property
    def caller_timed_out(self) -> bool | None:
        if self.caller_timeout is not None:
            return True
        return False if self.artifact_ok is not None else None

    @property
    def observed_attempt_count(self) -> int | None:
        if not self.physical_attempts and self.artifact_ok is None:
            return None
        if self.caller_timeout and self.caller_timeout.attempt_id is not None and not any(
            a.attempt_id == self.caller_timeout.attempt_id for a in self.physical_attempts
        ):
            return None
        return self.attempts


class ToolAuditUnavailable(RuntimeError):
    """The audit source could not supply a trustworthy step summary."""


__all__ = [
    "RiskLevel",
    "ToolExposure",
    "SideEffectType",
    "ToolErrorKind",
    "ToolError",
    "ToolBusinessEffect",
    "ToolConcurrency",
    "ToolLoading",
    "ToolGovernance",
    "ToolBindingIdentity",
    "ToolDefinition",
    "ToolArtifact",
    "ToolInvocationEvent",
    "ToolAuditCall",
    "ToolExecutionAttempt",
    "ToolCallerTimeout",
    "ToolAuditSummary",
    "ToolAuditUnavailable",
]
