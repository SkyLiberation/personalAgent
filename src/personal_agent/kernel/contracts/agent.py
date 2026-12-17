from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated, Any, Iterator, Literal, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.tool import PluginName


AgentBindingRef = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
AgentProtocol = Literal["a2a_jsonrpc", "local", "http"]
ChildAgentRunStatus = Literal[
    "created", "queued", "running", "waiting", "blocked_approval",
    "cancel_requested", "cancelling", "completed", "completed_degraded",
    "cancelled", "failed", "timed_out",
]
CAPACITY_OCCUPYING_AGENT_RUN_STATUSES: tuple[ChildAgentRunStatus, ...] = (
    "created",
    "queued",
    "running",
    "waiting",
    "cancel_requested",
    "cancelling",
)
ChildAgentRunEventType = Literal[
    "submitted",
    "status_changed",
    "stream_delta",
    "artifact_created",
    "completed",
    "failed",
    "cancelled",
    "timed_out",
]


class AgentSubmissionOutcomeUnknown(RuntimeError):
    """A reserved provider submission cannot be safely retried or reconciled."""


class AgentCapacityUnavailable(RuntimeError):
    """The provider's durable in-flight run limit is currently exhausted."""


@dataclass(frozen=True, slots=True)
class AgentGovernance:
    exposure: str = "public_agent"
    risk_level: str = "medium"
    side_effects: tuple[str, ...] = ("external_network",)
    permission_scope: str = "agent:invoke"
    data_egress_class: str = "content"
    trust_level: str = "external"
    timeout_seconds: float = 120.0
    rate_limit_per_minute: int | None = None
    max_concurrent_runs: int | None = None
    allowed_domains: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.max_concurrent_runs is not None and self.max_concurrent_runs < 1:
            raise ValueError("max_concurrent_runs must be positive when configured")


class SubagentProfile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    agent_id: PluginName
    provider: str = Field(min_length=1)
    protocol: AgentProtocol
    target_digest: AgentBindingRef | None = None
    description: str = ""
    semantic_domains: tuple[str, ...] = ()
    task_types: tuple[str, ...] = ()
    model_profile: str = "default"
    skill_ids: tuple[str, ...] = ()
    capability_ids: tuple[str, ...] = ()
    allowed_operations: tuple[str, ...] = ()
    max_turns: int = 12
    max_runtime_seconds: int = 120
    can_delegate: bool = False
    governance: AgentGovernance = Field(default_factory=AgentGovernance)

    @model_validator(mode="after")
    def validate_target(self) -> "SubagentProfile":
        if (self.protocol == "local") != (self.target_digest is None):
            raise ValueError("只有外部 Agent 需要声明稳定的提供方目标摘要")
        return self

    @property
    def binding_ref(self) -> AgentBindingRef:
        if self.target_digest is None:
            raise ValueError("外部 Agent 必须声明稳定的提供方目标摘要")
        return canonical_digest((self.agent_id, self.provider, self.protocol, self.target_digest))


@dataclass(frozen=True, slots=True)
class AgentTask:
    task_text: str
    task_type: str = "research"
    input: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AgentGatewayContext:
    execution_scope: ExecutionScope
    source_platform: str = ""
    confirmed: bool = False


@dataclass(frozen=True, slots=True)
class AgentArtifact:
    agent_run_id: str
    kind: str
    artifact_ref: ResourceRef
    producer_verification_status: Literal["unverified", "verified", "rejected"] = "unverified"


@dataclass(frozen=True, slots=True)
class ChildAgentRunEvent:
    event_id: str
    agent_run_id: str
    type: ChildAgentRunEventType
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ChildAgentRunDefinition:
    agent_run_id: str
    agent_id: str
    agent_binding_ref: AgentBindingRef
    task: AgentTask
    context: AgentGatewayContext
    submission_key: str = ""
    authorization_digest: str = ""
    execution_command_digest: str = ""


@dataclass(frozen=True, slots=True)
class ChildAgentRunProjection:
    agent_run_id: str
    status: ChildAgentRunStatus
    external_task_id: str | None = None
    result: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


@dataclass(frozen=True, slots=True)
class ChildAgentArtifactIndex:
    agent_run_id: str
    artifacts: tuple[AgentArtifact, ...] = ()


@dataclass(frozen=True, slots=True)
class ChildAgentRunRecord:
    definition: ChildAgentRunDefinition
    projection: ChildAgentRunProjection
    artifact_index: ChildAgentArtifactIndex
    events: tuple[ChildAgentRunEvent, ...] = ()


@dataclass(frozen=True, slots=True)
class ReservedAgentSubmission:
    run: ChildAgentRunRecord
    created: bool


@dataclass(frozen=True, slots=True)
class ChildAgentRunOutcome:
    run: ChildAgentRunRecord
    output_text: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


class AgentAdapter(Protocol):
    profile: SubagentProfile

    def invoke(self, task: AgentTask, context: AgentGatewayContext) -> ChildAgentRunOutcome: ...

    def submit(
        self,
        task: AgentTask,
        context: AgentGatewayContext,
        *,
        submission_key: str,
    ) -> ChildAgentRunRecord: ...

    def lookup_submission(
        self,
        submission_key: str,
        task: AgentTask,
        context: AgentGatewayContext,
    ) -> ChildAgentRunRecord | None: ...

    def poll(self, run: ChildAgentRunRecord, context: AgentGatewayContext) -> ChildAgentRunRecord: ...

    def cancel(self, run: ChildAgentRunRecord, context: AgentGatewayContext) -> ChildAgentRunRecord: ...

    def stream(self, run: ChildAgentRunRecord, context: AgentGatewayContext) -> Iterator[ChildAgentRunEvent]: ...


def new_agent_run_id() -> str:
    return f"arun_{uuid4().hex[:16]}"


def new_agent_event_id() -> str:
    return f"aevt_{uuid4().hex[:16]}"


__all__ = [
    "AgentAdapter",
    "AgentBindingRef",
    "AgentArtifact",
    "AgentCapacityUnavailable",
    "AgentSubmissionOutcomeUnknown",
    "CAPACITY_OCCUPYING_AGENT_RUN_STATUSES",
    "ChildAgentArtifactIndex",
    "ChildAgentRunDefinition",
    "ChildAgentRunEvent",
    "ChildAgentRunEventType",
    "AgentGatewayContext",
    "AgentGovernance",
    "AgentProtocol",
    "ChildAgentRunProjection",
    "ChildAgentRunRecord",
    "ReservedAgentSubmission",
    "ChildAgentRunOutcome",
    "ChildAgentRunStatus",
    "AgentTask",
    "SubagentProfile",
    "new_agent_event_id",
    "new_agent_run_id",
]
