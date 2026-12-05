from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import uuid4

from pydantic import (
    AliasChoices, AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter, ValidationInfo,
    field_validator, model_serializer, model_validator,
)
from personal_agent.capabilities.contracts.model import ModelActionInvocation, ModelAssistantMessage, ModelCapacityCheck, ModelHistoryEntry, ModelToolExchange, StructuredModelRequest, ModelActionDefinition, ModelOutputTransport, ToolStepHandlerKey, model_request_digest
from personal_agent.capabilities.contracts.model import ModelAttemptRecord, ModelSelection
from personal_agent.kernel.contracts.answer_result import ConversationAnswerSegment

from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.background import CompletionNotice, ParentTaskBinding
from .injected_context import InjectedContext
from personal_agent.kernel.contracts.answer_result import AnswerProtocolVersion, AnswerResultConfig
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, SessionId, TurnId
from personal_agent.kernel.contracts.tool import ConversationToolProfile, ToolBindingIdentity
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.timing import ProcessInstant
from .turn_timing import TurnTiming
from .session_goal import GoalRoundSource
from .deferred_results import JobResultSource
from personal_agent.kernel.contracts.tool_result import ToolResultView
from personal_agent.application.conversation.workspace_changes import WorkspaceChangeConfirmation, WorkspaceChangeOperation
from personal_agent.application.artifacts.models import (
    ArtifactResourceItem,
    ArtifactWriteReceipt,
    ContentDigest,
)
from personal_agent.application.retrieval_experiment.models import (
    ExperimentToolArgs,
    ExperimentRecord,
)
from personal_agent.application.bash_execution.models import (
    BashArgs,
    BashExecutionCommand,
    BashExecutionFact,
    BashExecutionReceipt,
    BashWorkspaceFile,
)
from .tool_requests import WriteArtifactArgs
from .skills import LOAD_SKILL_CAPABILITY, LoadedSkillIdentity, PublishedSkillScripts
from .mcp_loading import MCPLoadReceipt, MCPToolDirectory
from .history_models import (
    HistoryActivation, HistoryCompactionCheckpoint, HistoryItemKey, InvocationHistoryBinding,
)
from .errors import ConversationOperationConflict




class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")




_USER_MESSAGE_CONTENT = TypeAdapter(Annotated[str, Field(max_length=20_000)])


class ConversationMessage(_StrictModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        json_schema_extra={
            "if": {"properties": {"role": {"const": "user"}}},
            "then": {"properties": {"content": _USER_MESSAGE_CONTENT.json_schema()}},
        },
    )

    role: Literal["user", "assistant", "system"]
    content: str = Field(min_length=1)

    @field_validator("content")
    @classmethod
    def validate_user_content(cls, content: str, info: ValidationInfo) -> str:
        if info.data.get("role") == "user":
            return _USER_MESSAGE_CONTENT.validate_python(content)
        return content


class TurnSteeringRequest(_StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    client_request_id: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=20_000)


class TurnSteering(TurnSteeringRequest):
    after_step: int = Field(ge=0)


class TurnStartEvent(_StrictModel):
    """Live notification that a Conversation Turn has been registered."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Literal["turn/start"] = "turn/start"
    scope: ExecutionScope


class UserMessageEvent(_StrictModel):
    """Live notification of original user text committed to a Conversation Turn."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Literal["user/message"] = "user/message"
    scope: ExecutionScope
    content: str = Field(min_length=1)
    source: Literal["user", "steering"]


class StepEndEvent(_StrictModel):
    """Live notification that a journaled Conversation Step has closed."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Literal["step/end"] = "step/end"
    scope: ExecutionScope
    step: int = Field(ge=1)
    revision: int | None = None


ConversationEvent = TurnStartEvent | UserMessageEvent | StepEndEvent


WORKING_PLAN_MAX_STEPS = 12


class WorkingPlanStepProposal(_StrictModel):
    step_id: str | None = Field(default=None, min_length=1, max_length=100)
    description: str = Field(
        min_length=1,
        max_length=1_000,
        description=(
            "In the user's language, state the verifiable work result and its acceptance "
            "condition using the equivalent of 'Result: ...; Complete when: ...'; do not "
            "state only a search, read, tool call, or other activity."
        ),
    )
    status: Literal["pending", "in_progress", "completed", "cancelled"] = "pending"


class WorkingPlanProposal(_StrictModel):
    goal: str | None = Field(
        default=None, min_length=1, max_length=4_000,
        description="The plan goal. Required for a new plan. Omit to keep the current goal.",
    )
    grounding: str | None = Field(
        default=None,
        max_length=4_000,
        description=(
            "Observed facts, constraints, trade-offs, and source references that "
            "justify this plan. State evidence already learned here; do not turn it "
            "into a future activity step. Omit to keep the current basis or use an empty string to clear it."
        ),
    )
    steps: tuple[WorkingPlanStepProposal, ...] | None = Field(
        default=None, max_length=WORKING_PLAN_MAX_STEPS,
        description="Steps to save. Omit all arguments to read the current plan.",
    )
    merge: bool = Field(
        default=False,
        description="True updates existing steps by ID and appends new steps. False replaces the list.",
    )

    @model_validator(mode="after")
    def _validate_read_arguments(self) -> "WorkingPlanProposal":
        if self.steps is None and (self.goal is not None or self.grounding is not None or self.merge):
            raise ValueError("writing a working plan requires steps")
        return self


class ConversationWorkingPlanStep(_StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    step_id: str = Field(min_length=1, max_length=100)
    description: str = Field(
        min_length=1,
        max_length=1_000,
        description=(
            "The admitted verifiable work result and its explicit completion condition."
        ),
    )
    status: Literal["pending", "in_progress", "completed", "cancelled", "superseded"]
    completion_action_ids: tuple[str, ...] = ()


class ConversationWorkingPlan(_StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    plan_id: str = Field(min_length=1)
    revision: int = Field(ge=1)
    goal: str = Field(min_length=1, max_length=4_000)
    grounding: str = Field(default="", max_length=4_000)
    steps: tuple[ConversationWorkingPlanStep, ...] = Field(max_length=WORKING_PLAN_MAX_STEPS)

    @model_validator(mode="after")
    def _has_at_most_one_active_step(self) -> "ConversationWorkingPlan":
        if sum(step.status == "in_progress" for step in self.steps) > 1:
            raise ValueError("working plan can have at most one in_progress step")
        return self


class ToolCallProposal(_StrictModel):
    kind: Literal["tool_call"] = "tool_call"
    action_id: str = Field(
        default_factory=lambda: f"act_{uuid4().hex[:16]}", min_length=1
    )
    tool_name: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)
    binding: ToolBindingIdentity
    handler_key: ToolStepHandlerKey | None = None
    concurrency: Literal["parallel", "exclusive"] = "exclusive"
    deduplicate: bool = False
    read_only: bool = False
    planning_safe: bool = False


ActionProposal = ToolCallProposal


class FinalMessage(_StrictModel):
    """The writer owns ordered answer text and its evidence references."""

    kind: Literal["final_message"] = "final_message"
    disposition: Literal["answer", "clarification_required", "limitation", "failed"]
    segments: tuple[ConversationAnswerSegment, ...] = Field(min_length=1)

    @property
    def message(self) -> str:
        return "".join(segment.text for segment in self.segments)


class ReportTurnStatusArguments(_StrictModel):
    message: str = Field(min_length=1)
    disposition: Literal["limitation", "failed"]

    @field_validator("message")
    @classmethod
    def require_visible_message(cls, message: str) -> str:
        if not message.strip():
            raise ValueError("a turn status requires a visible explanation")
        return message


ExecutionRestriction = Literal["read_only", "plan_review", "paused"]


class RestrictExecutionArguments(_StrictModel):
    mode: ExecutionRestriction


class RequestClarificationArguments(_StrictModel):
    question: str = Field(min_length=1, max_length=2_000, pattern=r"\S")


class AnswerResultInvocation(_StrictModel):
    """A bound native operation; its module owns the business parameter decode."""

    call_id: str = Field(min_length=1)
    operation: str = Field(min_length=1)
    arguments: dict[str, Any]


class SubmittedFinal(_StrictModel):
    """Journal-owned complete submission; never a successful verification fact."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["submitted_final"] = "submitted_final"
    action_id: str
    resource_ref: ResourceRef
    final: FinalMessage


class EffectiveToolCapability(_StrictModel):
    name: str
    wire_name: str | None = None
    description: str
    input_schema: dict[str, Any]
    strict: bool = True
    model_integer_string_fields: tuple[str, ...] = ()
    read_only: bool
    planning_safe: bool
    safely_retryable: bool
    emits_verified_artifact: bool = False
    binding: ToolBindingIdentity | None = None
    handler_key: ToolStepHandlerKey | None = None
    step_note: str = ""
    concurrency: Literal["parallel", "exclusive"] = "exclusive"
    tool_loading: Literal["eager", "on-demand"] | None = None


class EffectiveCapabilities(_StrictModel):
    """Transient projection from registries and current availability."""

    tools: tuple[EffectiveToolCapability, ...] = ()
    mcp_directories: tuple[MCPToolDirectory, ...] = ()


class ActionProtocolDiagnostic(_StrictModel):
    field_path: str
    error_type: str


OFFLOADED_OUTPUT_REFETCH = "offloaded_output_refetch"


class ToolRejection(_StrictModel):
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


class DecisionFeedback(_StrictModel):
    kind: Literal["decision_feedback"] = "decision_feedback"
    action_id: str
    action_name: str = ""
    reason_code: str
    action_diagnostics: tuple[ActionProtocolDiagnostic, ...] = ()
    rejected_action_invocations: tuple[ModelActionInvocation, ...] = ()
    working_plan_revision: int | None = Field(default=None, ge=1)
    decision_turn: int | None = Field(
        default=None,
        ge=1,
        description=(
            "ConversationService binds feedback to the model decision that produced it "
            "when committing inputs. None denotes feedback without a model decision."
        ),
    )
    message: str
    repairable_fields: tuple[str, ...] = ()
    immutable_fields: tuple[str, ...] = ()
    required_repair: str = ""
    disposition: Literal["revise", "clarify", "fail_closed"] = "revise"
    artifact_recovery_ref: ResourceRef | None = None
    tool_rejection: ToolRejection | None = None

    @model_serializer(mode="wrap")
    def serialize_artifact_recovery(self, handler):
        value = handler(self)
        if self.artifact_recovery_ref is None:
            value.pop("artifact_recovery_ref", None)
        if self.tool_rejection is None:
            value.pop("tool_rejection", None)
        return value

    def before_dispatch(self, *, batch: tuple[str, ...] | None = None) -> "DecisionFeedback":
        evidence = ToolRejection(phase="before_dispatch", scope="batch" if batch is not None else "call",
                                 call_ids=tuple(dict.fromkeys(batch)) if batch is not None else (self.action_id,))
        return self.model_copy(update={"tool_rejection": evidence})

    @model_validator(mode="after")
    def validate_repair_paths(self) -> "DecisionFeedback":
        overlap = set(self.repairable_fields).intersection(self.immutable_fields)
        if overlap:
            fields = ", ".join(sorted(overlap))
            raise ValueError(
                "repairable_fields and immutable_fields must be disjoint; "
                f"overlap: {fields}"
            )
        return self


class ActionObservation(_StrictModel):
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
        if self.job_output_notice is None:
            serialized.pop("job_output_notice", None)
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
    job_output_notice: CompletionNotice | None = None
    skill_scripts: PublishedSkillScripts | None = None
    mcp_load_receipt: MCPLoadReceipt | None = None
    plan_step_id: str | None = Field(default=None, min_length=1, max_length=100)
    execution_request_digest: str | None = Field(
        default=None,
        min_length=64,
        max_length=64,
        description=(
            "Digest of the tool arguments, or of the exact accepted request for a pre-dispatch cancellation."
        ),
    )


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


class ArtifactSourceInput(_StrictModel):
    """Readable metadata only; no source line has been returned by this input."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["artifact_source"] = "artifact_source"
    resource: ArtifactResourceItem


class _AcceptedToolRequest(_StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    action_id: str = Field(min_length=1)
    origin: ModelToolOrigin
    execution_scope: ExecutionScope
    request_digest: ContentDigest
    binding: ToolBindingIdentity
    plan_step_id: str | None = None


class AcceptedArtifactToolRequest(_AcceptedToolRequest):
    tool_name: Literal["write_artifact"] = "write_artifact"
    arguments: WriteArtifactArgs
    receipt: ArtifactWriteReceipt | None = None
    failure: ActionObservation | None = None


class AcceptedExperimentToolRequest(_AcceptedToolRequest):
    tool_name: Literal["retrieval_experiment"] = "retrieval_experiment"
    arguments: ExperimentToolArgs


class AcceptedBashToolRequest(_AcceptedToolRequest):
    tool_name: Literal["bash"] = "bash"
    arguments: BashArgs
    workspace_files: tuple[BashWorkspaceFile, ...] = ()
    command: BashExecutionCommand | None = None
    execution: BashExecutionFact | None = None
    receipt: BashExecutionReceipt | None = None


AcceptedToolRequest = Annotated[
    AcceptedArtifactToolRequest | AcceptedExperimentToolRequest | AcceptedBashToolRequest,
    Field(discriminator="tool_name"),
]


class MCPWriteDispatch(_StrictModel):
    """An original MCP write that reached the dispatch boundary in this turn."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    action_id: str = Field(min_length=1)
    origin: ModelToolOrigin
    tool_name: str = Field(min_length=1)
    request_digest: ContentDigest
    binding: ToolBindingIdentity


class RunExecutionBudget(_StrictModel):
    """Read-only projection of the run's existing execution facts and reservations."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    consumed_seconds: float = Field(ge=0, allow_inf_nan=False)
    remaining_seconds: float = Field(ge=0, allow_inf_nan=False)
    unsettled_action_ids: tuple[str, ...] = ()


class PlanReviewVote(_StrictModel):
    plan_id: str = Field(min_length=1)
    revision: int = Field(ge=1)
    decision: Literal["approve", "reject"]


class PlanReviewResolution(PlanReviewVote):
    call_id: str
    after_step: int = Field(ge=1)


InteractionInput = (
    DecisionFeedback
    | ActionObservation
    | SubmittedFinal
    | ArtifactSourceInput
    | PlanReviewResolution
)


class LoopBudgetPolicy(_StrictModel):
    policy_revision: str = "interaction-loop-v1"
    max_model_turns: int = Field(default=8, ge=1)
    max_tool_calls: int | None = Field(default=12, ge=0)
    max_agent_calls: int = Field(default=4, ge=0)
    max_total_tokens: int = Field(default=32_000, ge=1)
    max_concurrency: int = Field(default=4, ge=1)


class CommittedUsage(_StrictModel):
    provider_usage_complete: bool = False
    model_calls: int | None = None
    model_turns: int = 0
    tool_calls: int = 0
    agent_calls: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int = 0


class TurnContextComposition(_StrictModel):
    """What one decision turn's model input was actually made of.

    ``usage.total_tokens`` is one scalar, so it cannot say whether a turn's input
    was mostly capability definitions or mostly accumulated observations. Those
    are different problems with different remedies, and neither can be measured
    against a baseline without this breakdown.

    The five character counts are disjoint and sum to the provider-neutral
    assembled input, so a
    segment's share is a ratio rather than an estimate. Characters rather than
    tokens: message counts use the exact strings sent and action definitions use
    their canonical Port serialization; a tokenizer would introduce a second,
    Provider-dependent measure of the same input.
    ``input_tokens`` is the Provider's own report for this turn, which is what
    makes the characters-to-tokens ratio observable instead of assumed.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    turn_index: int = Field(ge=0)
    capability_projection_chars: int = Field(ge=0)
    model_action_definition_chars: int = Field(default=0, ge=0)
    system_prompt_other_chars: int = Field(ge=0)
    conversation_messages_chars: int = Field(ge=0)
    typed_inputs_chars: int = Field(ge=0)
    native_history_chars: int = Field(default=0, ge=0)
    prompt_version: str = ""
    input_tokens: int | None = None
    capacity: ModelCapacityCheck | None = None
    history_input_pressure_tokens: int | None = Field(default=None, ge=0)
    invocation_id: str | None = None

    @property
    def total_chars(self) -> int:
        return (
            self.capability_projection_chars
            + self.model_action_definition_chars
            + self.system_prompt_other_chars
            + self.conversation_messages_chars
            + self.typed_inputs_chars
            + self.native_history_chars
        )


class ResearchExperimentDeliveryBinding(_StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    submission_ref: ResourceRef
    body_digest: ContentDigest
    frozen_ref: ResourceRef
    final_result_refs: tuple[ResourceRef, ...] = Field(min_length=1)
    candidate_development_refs: tuple[ResourceRef, ...] = ()
    manifest_digest: ContentDigest | None = None


class ResearchExperimentDelivery(_StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    binding: ResearchExperimentDeliveryBinding
    reproduction_ref: ResourceRef | None = None
    bundle_ref: ResourceRef | None = None
    report_ref: ResourceRef | None = None


class ModelCallDisposition(_StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    call_id: str = Field(min_length=1)
    operation: Literal["working_plan", "read_working_plan", "answer_result", "request_clarification", "restrict_execution"]
    restriction: ExecutionRestriction | None = None
    status: Literal["accepted", "deferred"]
    plan_id: str | None = None
    plan_revision: int | None = Field(default=None, ge=1)
    working_plan_snapshot: ConversationWorkingPlan | None = None
    plan_waiting: bool = False
    plan_review_message: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def _bound_control_fact(self):
        if (self.operation == "restrict_execution" and self.status == "accepted") != (self.restriction is not None):
            raise ValueError("accepted execution restriction requires its mode")
        if (self.plan_id is None) != (self.plan_revision is None):
            raise ValueError("plan disposition requires both identity and revision")
        if self.operation == "working_plan" and self.status == "accepted" and self.plan_id is None:
            raise ValueError("accepted plan disposition requires its canonical version")
        if self.working_plan_snapshot is not None and (
            self.operation not in ("working_plan", "read_working_plan")
            or self.status != "accepted"
            or (self.plan_id, self.plan_revision)
            != (self.working_plan_snapshot.plan_id, self.working_plan_snapshot.revision)
        ):
            raise ValueError("working plan snapshot must match its accepted call and version")
        if self.plan_waiting and (self.operation != "working_plan" or self.working_plan_snapshot is None):
            raise ValueError("waiting for plan review requires an accepted plan snapshot")
        if self.plan_review_message is not None and not self.plan_waiting:
            raise ValueError("a plan review message requires a waiting plan")
        return self


class StoredModelRequest(_StrictModel):
    """Serializable original Port request; code type is restored only on schema match."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    operation: str
    version: str
    messages: tuple[dict[str, Any], ...]
    output_type_name: str | None
    output_schema: dict[str, Any] | None
    context_projection_ref: str
    consumer_key: str | None = None
    sensitivity: Literal["public", "internal", "confidential", "restricted"]
    temperature: int | float
    max_tokens: int | None
    reasoning_effort: Literal["none", "minimal", "low", "medium", "high", "xhigh"] | None
    kind: Literal["structured", "tool_calling", "text"]
    action_definitions: tuple[ModelActionDefinition, ...]
    action_choice: Literal["none", "auto", "required"] | None
    response_format: dict[str, Any] | None
    output_transport: ModelOutputTransport | None
    extra_body: dict[str, Any] | None
    metadata: dict[str, Any]
    max_output_repairs: int
    model_history: tuple[ModelHistoryEntry, ...]
    request_digest: str

    @classmethod
    def from_request(cls, request):
        from dataclasses import fields
        values = {field.name: getattr(request, field.name) for field in fields(request)
                  if field.name != "output_type"}
        return cls(**values,
            output_type_name=f"{request.output_type.__module__}.{request.output_type.__qualname__}" if request.kind == "structured" else None,
            output_schema=request.output_type.model_json_schema() if request.kind == "structured" else None,
            request_digest=model_request_digest(request))

    def restore(self, output_type):
        if self.kind == "structured" and (self.output_type_name != f"{output_type.__module__}.{output_type.__qualname__}"
                or self.output_schema != output_type.model_json_schema()):
            raise ValueError("未完成模型调用的原输出契约已变化，不能嫁接新请求。")
        values = {name: getattr(self, name) for name in StructuredModelRequest.__dataclass_fields__
                  if name != "output_type"}
        values["messages"] = list(self.messages)
        request = StructuredModelRequest(**values, output_type=output_type)
        if model_request_digest(request) != self.request_digest:
            raise ValueError("已存模型调用原请求摘要不匹配。")
        return request


class ModelRequestReference(_StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    invocation_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    operation: str
    request_digest: ContentDigest
    content_digest: ContentDigest
    context_projection_ref: str
    consumer_key: str | None = None
    output_type_name: str | None
    output_schema_digest: ContentDigest | None
    max_output_repairs: int = Field(ge=0)
    kind: Literal["structured", "tool_calling", "text"]


class ModelResponseReference(_StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    invocation_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    attempt_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    sequence: int = Field(ge=0)
    content_digest: ContentDigest


class ToolCallInterval(BaseModel):
    """Caller-side boundaries of one model tool, including time awaiting confirmation."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    call_id: str = Field(min_length=1)
    started_at: AwareDatetime
    settled_at: AwareDatetime | None = None
    accepted: bool = False
    dispatch_protection: Literal["none", "may_have_dispatched"] = "none"
    local_handler: bool = False
    tool_name: str | None = None
    tool_binding: ToolBindingIdentity | None = None

    @model_validator(mode="after")
    def validate_binding(self) -> "ToolCallInterval":
        if (self.tool_name is None) != (self.tool_binding is None):
            raise ValueError("tool interval must bind its name and declaration together")
        if self.accepted and self.tool_name is None:
            raise ValueError("accepted tool interval must bind the admitted tool")
        if self.dispatch_protection != "none" and not self.accepted:
            raise ValueError("protected dispatch requires scheduler acceptance")
        return self

    def settle(self, settled_at: datetime) -> "ToolCallInterval":
        return self.model_copy(update={"settled_at": settled_at})

    @classmethod
    def settle_batch(
        cls, call_ids: Iterable[str], started_at: datetime, *, pending: Mapping[str, "ToolCallInterval"] | None = None,
    ) -> tuple["ToolCallInterval", ...]:
        settled_at = datetime.now(UTC)
        return tuple(pending[call_id].settle(settled_at) if pending is not None and call_id in pending
                     else cls(call_id=call_id, started_at=started_at, settled_at=settled_at) for call_id in call_ids)

    def extends(self, previous: "ToolCallInterval") -> bool:
        return (self.started_at == previous.started_at and self.local_handler == previous.local_handler
                and (self.tool_name, self.tool_binding) == (previous.tool_name, previous.tool_binding)
                and (not previous.accepted or self.accepted)
                and self.dispatch_protection == previous.dispatch_protection
                and (previous.settled_at is None or self == previous))


class StepModelBinding(_StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    selection: ModelSelection | None = None
    selection_revision: int | None = Field(default=None, ge=0)
    transport_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def check_selection_revision(self) -> "StepModelBinding":
        selected = self.selection is not None
        if selected != (self.selection_revision is not None) or selected != (self.transport_id is not None):
            raise ValueError("step selection must carry its session revision and transport identity")
        return self


class PreparingModelStep(_StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    invocation_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    step_no: int = Field(ge=1)
    started_at: ProcessInstant
    binding: StepModelBinding


class ModelDecisionRecord(_StrictModel):
    """Journal-owned invocation and actual responses, including invalid output."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    invocation_id: str = Field(min_length=1)
    operation: str = Field(min_length=1)
    request: ModelRequestReference
    history: InvocationHistoryBinding | None = None
    prepared_composition: TurnContextComposition | None = None
    step_no: int | None = Field(default=None, ge=1, validation_alias=AliasChoices("step_no", "turn_index"))
    step_binding: StepModelBinding | None = None
    step_started_at: ProcessInstant | None = None
    assistant_assembled_at: ProcessInstant | None = None
    step_closed_at: ProcessInstant | None = None
    input_start: int = Field(ge=0)
    attempts: tuple[ModelAttemptRecord, ...] = ()
    response_refs: tuple[ModelResponseReference, ...] = ()
    assistant: ModelAssistantMessage | None = None
    protocol_exchanges: tuple[ModelToolExchange, ...] = ()
    dispositions: tuple[ModelCallDisposition, ...] = ()
    tool_intervals: tuple[ToolCallInterval, ...] = ()
    blocked_by: HistoryItemKey | None = None
    status: Literal["pending", "decoded", "invalid", "failed"] = "pending"
    diagnostics: str | None = None
    consumed: bool = False

    def with_tool_intervals(self, observations: Iterable[ToolCallInterval]) -> "ModelDecisionRecord":
        if not observations:
            return self
        intervals = {item.call_id: item for item in self.tool_intervals}
        call_ids = set(self.assistant.call_ids) if self.assistant is not None else set()
        for item in observations:
            if item.call_id not in call_ids:
                raise ConversationOperationConflict("工具计时缺少同一步骤的原生调用")
            previous = intervals.get(item.call_id)
            if previous is not None and not item.extends(previous):
                raise ConversationOperationConflict("已记录的工具计时不可改写")
            intervals[item.call_id] = item
        merged = tuple(intervals.values())
        return self if merged == self.tool_intervals else self.model_copy(update={"tool_intervals": merged})

    def consume(self) -> "ModelDecisionRecord":
        if self.consumed:
            return self
        return self.model_copy(update={"consumed": True,
            "step_closed_at": ProcessInstant.now() if self.step_no is not None else None})

    @property
    def active_response_refs(self) -> tuple[ModelResponseReference, ...]:
        timed_out = {attempt.attempt_id for attempt in self.attempts if attempt.caller_timed_out}
        return tuple(ref for ref in self.response_refs if ref.attempt_id not in timed_out)

    @model_validator(mode="after")
    def _original_references_are_bound(self):
        interval_ids = {interval.call_id for interval in self.tool_intervals}
        if len(interval_ids) != len(self.tool_intervals) or interval_ids.difference(
            self.assistant.call_ids if self.assistant else ()
        ):
            raise ValueError("tool interval must belong to one native call of this decision")
        if self.request.invocation_id != self.invocation_id or self.request.operation != self.operation:
            raise ValueError("model request reference is bound to another invocation")
        if self.request.kind == "tool_calling":
            if self.step_no is None and not (self.consumed and not self.response_refs):
                raise ValueError("a main model decision must be registered as a Step")
        elif self.step_no is not None:
            raise ValueError("only a main model decision belongs to a Step")
        if len({ref.attempt_id for ref in self.response_refs}) != len(self.response_refs):
            raise ValueError("model response references repeat an attempt identity")
        attempts = {item.attempt_id: item for item in self.attempts}
        if len(attempts) != len(self.attempts):
            raise ValueError("model invocation repeats a transport attempt")
        received = {a.attempt_id for a in self.attempts if a.decode_status is not None}
        if received != {ref.attempt_id for ref in self.response_refs}:
            raise ValueError("model receipt must be bound to its transport attempt")
        if any(ref.invocation_id != self.invocation_id or ref.sequence != index
               for index, ref in enumerate(self.response_refs)):
            raise ValueError("model response references are not in committed sequence")
        return self


class InteractionTrace(_StrictModel):
    job_result: JobResultSource | None = None
    goal_round: GoalRoundSource | None = None
    goal_job_origin: ParentTaskBinding | None = None
    direct_goal_command: str | None = None
    requested_session_creation: bool | None = None
    inherited_read_only: bool = False
    timing: TurnTiming | None = None
    source_platform: str = "web"
    deferred_deadline_at: AwareDatetime | None = None
    answer_protocol_version: AnswerProtocolVersion | None = None
    answer_result_binding: AnswerResultConfig | None = None
    tool_profile_binding: ConversationToolProfile = Field(default_factory=ConversationToolProfile)
    skill_scope_digest: ContentDigest | None = None
    history_activations: tuple[HistoryActivation, ...] = ()
    revision: int = Field(default=1, ge=1)
    turn_id: TurnId
    session_id: SessionId
    principal: AuthenticatedPrincipal
    messages: tuple[ConversationMessage, ...]
    steering: tuple[TurnSteering, ...] = ()
    input_artifact_refs: tuple[ResourceRef, ...] = ()
    accepted_tool_requests: tuple[AcceptedToolRequest, ...] = ()
    mcp_write_dispatches: tuple[MCPWriteDispatch, ...] = ()
    experiment_records: tuple[ExperimentRecord, ...] = ()
    research_experiment_delivery: ResearchExperimentDelivery | None = None
    deployment_digest: ContentDigest | None = None
    bash_authorization_digest: ContentDigest | None = None
    run_deadline_at: AwareDatetime | None = None
    max_execution_seconds: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    inputs: tuple[InteractionInput, ...] = ()
    usage: CommittedUsage = Field(default_factory=CommittedUsage)
    execution_order: tuple[str, ...] = ()
    concurrent_batches: tuple[tuple[str, ...], ...] = ()
    context_composition: tuple[TurnContextComposition, ...] = ()
    model_decisions: tuple[ModelDecisionRecord, ...] = ()
    preparing_model_step: PreparingModelStep | None = None
    final_message: FinalMessage | None = None
    workspace_changes: tuple[WorkspaceChangeOperation, ...] = ()
    working_plan: ConversationWorkingPlan | None = None

    @property
    def pending_main_decision(self) -> ModelDecisionRecord | None:
        return next((item for item in reversed(self.model_decisions)
                     if item.step_no is not None and not item.consumed), None)

    def reserve_main_step(self, binding: StepModelBinding) -> "InteractionTrace":
        if self.preparing_model_step is not None or self.pending_main_decision is not None:
            return self
        if self.final_message is not None:
            raise ConversationOperationConflict("已结束的轮次不能开始新的模型步骤")
        step = PreparingModelStep(
            invocation_id=uuid4().hex,
            step_no=max((item.step_no or 0 for item in self.model_decisions), default=0) + 1,
            started_at=ProcessInstant.now(), binding=binding,
        )
        return self.model_copy(update={"revision": self.revision + 1, "preparing_model_step": step})

    def validate_model_step_transition(self, previous: "InteractionTrace") -> None:
        before = previous.preparing_model_step
        after = self.preparing_model_step
        if before is not None and after != before:
            added = self.model_decisions[len(previous.model_decisions):]
            registered = any((item.invocation_id, item.step_no, item.step_started_at, item.step_binding)
                             == (before.invocation_id, before.step_no, before.started_at, before.binding)
                             for item in added)
            if after is not None or (not registered and self.final_message is None):
                raise ConversationOperationConflict("已固定的模型步骤必须按原绑定登记或结束")
        if before is None and after is not None and previous.pending_main_decision is not None:
            raise ConversationOperationConflict("上一模型步骤尚未结束")
        if any(old.step_binding != new.step_binding
               for old, new in zip(previous.model_decisions, self.model_decisions)):
            raise ConversationOperationConflict("模型步骤绑定不可改写")

    @property
    def history_compaction(self) -> HistoryCompactionCheckpoint | None:
        return next((item.summary.checkpoint for item in reversed(self.history_activations)
                     if item.summary is not None), None)

    @model_validator(mode="before")
    @classmethod
    def read_retired_metadata(cls, value):
        if not isinstance(value, dict):
            return value
        return {key: item for key, item in value.items() if key != "review_criteria"}

    @model_validator(mode="before")
    @classmethod
    def read_legacy_pending_steps(cls, value):
        if not isinstance(value, dict) or not isinstance(value.get("model_decisions"), (list, tuple)):
            return value
        records = []
        latest_step_no = 0
        for record in value["model_decisions"]:
            if isinstance(record, dict):
                request = record.get("request")
                # Old snapshots first numbered a main request when its response arrived.
                if ("step_no" not in record and "turn_index" in record and record["turn_index"] is None
                        and not record.get("consumed") and isinstance(request, dict)
                        and request.get("kind") == "tool_calling"):
                    record = {**record, "turn_index": latest_step_no + 1}
                step_no = record.get("step_no", record.get("turn_index"))
                if isinstance(step_no, int):
                    latest_step_no = step_no
            records.append(record)
        return {**value, "model_decisions": records}

    @property
    def responded_steps(self) -> tuple[ModelDecisionRecord, ...]:
        return tuple(record for record in self.model_decisions if record.step_no is not None and record.active_response_refs)

    @property
    def plan_review_resolutions(self) -> tuple[PlanReviewResolution, ...]:
        return tuple(item for item in self.inputs if isinstance(item, PlanReviewResolution))

    @property
    def pending_plan_review(self) -> ModelCallDisposition | None:
        if self.final_message is not None:
            return None
        step = next(iter(reversed(self.responded_steps)), None)
        if step is None or not step.consumed:
            return None
        resolved = {item.call_id for item in self.plan_review_resolutions}
        return next((item for item in step.dispositions if item.plan_waiting and item.call_id not in resolved), None)

    def dispatch_cancelled(self, action_id: str, request_digest: str) -> bool:
        return any(isinstance(item, ActionObservation) and item.action_id == action_id
                   and item.status == "cancelled" and item.execution_request_digest == request_digest
                   for item in self.inputs)

    def require_tool_decision(self, origin: ModelToolOrigin, action_id: str) -> ModelDecisionRecord:
        record = next((step for step in self.responded_steps if step.invocation_id == origin.invocation_id), None)
        if record is None or record.assistant is None or action_id not in record.assistant.call_ids:
            raise ConversationOperationConflict("工具调用缺少匹配的原主模型决策")
        return record

    def decisions_with_tool_intervals(
        self, origin: ModelToolOrigin, intervals: tuple[ToolCallInterval, ...],
    ) -> tuple[ModelDecisionRecord, ...]:
        if not intervals:
            return self.model_decisions
        decision = self.require_tool_decision(origin, intervals[0].call_id)
        return tuple(decision.with_tool_intervals(intervals) if item == decision else item
                     for item in self.model_decisions)

    @property
    def current_step_no(self) -> int:
        """Step whose response owns the current decision, or zero before any response."""
        return next((record.step_no for record in reversed(self.model_decisions)
                     if record.step_no is not None and record.active_response_refs), 0)

    @property
    def bash_profile_digest(self) -> ContentDigest | None:
        return self.bash_authorization_digest or self.deployment_digest

    @property
    def execution_restrictions(self) -> frozenset[ExecutionRestriction]:
        approved_at = max((item.after_step for item in self.plan_review_resolutions if item.decision == "approve"), default=0)
        restrictions = {item.restriction for decision in self.model_decisions
                        for item in decision.dispositions if item.restriction is not None
                        and (item.restriction != "plan_review" or (decision.step_no or 0) > approved_at)}
        if self.inherited_read_only:
            restrictions.add("read_only")
        return frozenset(restrictions)

    @model_validator(mode="after")
    def execution_authorization_is_bound(self) -> InteractionTrace:
        if self.goal_job_origin is not None and (
            self.goal_round is None or self.source_platform != "web"
            or (self.goal_job_origin.principal, self.goal_job_origin.session_id) != (self.principal, self.session_id)
            or self.goal_job_origin.turn_id == self.turn_id
        ):
            raise ValueError("Goal 的作业来源必须是同会话中不同的用户轮")
        if self.inherited_read_only and self.goal_round is None and self.job_result is None:
            raise ValueError("Only an internal continuation may inherit a read-only boundary")
        if self.job_result is not None and (
            self.source_platform != "web" or self.goal_round is not None or not self.inherited_read_only
            or self.job_result.origin.principal != self.principal or self.job_result.origin.session_id != self.session_id
            or self.job_result.origin.turn_id == self.turn_id or self.messages[-1].role != "system"
        ):
            raise ValueError("Invalid background result turn binding")
        if self.direct_goal_command is not None and (
            self.goal_round is None or self.goal_round.round_number != 1 or len(self.messages) != 1
            or self.messages[0].role != "system"
        ):
            raise ValueError("只有空会话的首个 Goal 自动轮可附带真实创建命令")
        steps = [record.step_no for record in self.model_decisions if record.step_no is not None]
        if steps != sorted(set(steps)) or any(record.input_start > len(self.inputs) for record in self.model_decisions):
            raise ValueError("native decision history is out of order or outside committed interaction facts")
        if self.bash_authorization_digest is not None:
            if self.deployment_digest is not None:
                raise ValueError("同一运行不能同时绑定通用分析和检索部署")
            if self.run_deadline_at is None or self.max_execution_seconds is None:
                raise ValueError("Bash授权必须绑定截止及执行总额度")
        return self


ConversationTurnDisposition = Literal[
    "answer",
    "clarification_required",
    "confirmation_required",
    "plan_ready",
    "limitation",
    "failed",
    "waiting_results",
]


class ConversationSessionSummary(_StrictModel):
    session_id: SessionId
    title: str
    latest_turn_id: TurnId | None = None


class ConversationTurnView(_StrictModel):
    resources: tuple[ArtifactResourceItem, ...] = ()
    turn_id: TurnId
    session_id: SessionId
    disposition: ConversationTurnDisposition
    message: ConversationMessage
    pending_confirmation: WorkspaceChangeConfirmation | None = None
    working_plan: ConversationWorkingPlan | None = None


__all__ = [
    "ActionObservation",
    "ActionProposal",
    "CommittedUsage",
    "ConversationMessage",
    "ConversationWorkingPlan",
    "ConversationWorkingPlanStep",
    "ConversationTurnView",
    "DecisionFeedback",
    "EffectiveCapabilities",
    "EffectiveToolCapability",
    "FinalMessage",
    "InteractionTrace",
    "LoopBudgetPolicy",
    "ToolCallProposal",
    "TurnContextComposition",
    "WorkingPlanProposal",
    "WorkingPlanStepProposal",
]
