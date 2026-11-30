from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import uuid4

from pydantic import (
    AliasChoices, AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter, ValidationInfo,
    field_validator, model_serializer, model_validator,
)
from personal_agent.capabilities.contracts.model import ModelActionInvocation, ModelAssistantMessage, ModelCapacityCheck, ModelHistoryEntry, ModelToolExchange, StructuredModelRequest, ModelActionDefinition, ModelOutputTransport, model_request_digest
from personal_agent.capabilities.contracts.verification import (
    ActionGoalJudgment,
    ConversationAnswerSegment,
)

from personal_agent.application.knowledge_lifecycle.models import (
    KnowledgeDeleteOperationView,
)
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.answer_result import AnswerProtocolVersion, AnswerResultConfig
from personal_agent.kernel.contracts.goal import ConversationGoalMode
from personal_agent.kernel.feature_flags import FeatureFlags
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, SessionId, TurnId
from personal_agent.kernel.contracts.tool import ConversationToolProfile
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
from .skills import PublishedSkillScripts
from .history_models import (
    HistoryCompactionCheckpoint, HistoryItemKey, HistoryToolPruningBoundary, VerificationHistoryCheckpoint,
)
from .goal_models import AnalysisGoalRef, GoalItemId, GoalMaintenanceInvocation, GoalOperationRecord, GoalReadInvocation


ConversationInteractionMode = Literal["default", "auto"]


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

    role: Literal["user", "assistant"]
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


ConversationEvent = TurnStartEvent | UserMessageEvent | StepEndEvent


WORKING_PLAN_MAX_STEPS = 12


class WorkingPlanStepProposal(_StrictModel):
    step_id: str | None = Field(default=None, min_length=1, max_length=100)
    goal_item_ids: tuple[GoalItemId, ...] | None = Field(default=None, max_length=32,
        description="Active goal item IDs this step serves. Omit only to keep an existing step's IDs or when there is no structured goal.")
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
    goal_item_ids: tuple[GoalItemId, ...] = ()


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


class AgentDelegationProposal(_StrictModel):
    kind: Literal["agent_delegation"] = "agent_delegation"
    action_id: str = Field(
        default_factory=lambda: f"act_{uuid4().hex[:16]}", min_length=1
    )
    agent_id: str = Field(min_length=1)
    bounded_sub_goal: str = Field(min_length=1, max_length=4_000)
    context_projection_refs: tuple[str, ...] = ()
    expected_artifact_types: tuple[str, ...] = ()
    token_budget: int = Field(default=4_000, ge=1)
    cost_budget: float = Field(default=1.0, ge=0)
    time_budget_seconds: int = Field(default=240, ge=1, le=240)


class KnowledgeSaveSelection(_StrictModel):
    source_message_index: int = Field(ge=0)
    text_span: str = Field(min_length=1)


class KnowledgeSaveArguments(_StrictModel):
    selections: tuple[KnowledgeSaveSelection, ...] = Field(min_length=1)


class ListPersonalKnowledgeArguments(_StrictModel):
    limit: int = Field(default=20, ge=1, le=50)


class SearchPersonalKnowledgeArguments(_StrictModel):
    query: str = Field(
        min_length=1,
        max_length=4_000,
        description=(
            "The current user's positive request for which stored personal facts are needed."
        ),
    )
    limit: int = Field(default=8, ge=1, le=8)


class PersonalKnowledgeEvidenceCitation(_StrictModel):
    evidence_span_id: str = Field(min_length=1)
    quote: str = Field(min_length=1)
    locator: str = ""
    claim_ids: tuple[str, ...] = ()


class PersonalKnowledgeEvidenceSnapshot(_StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    question: str = Field(min_length=1)
    citations: tuple[PersonalKnowledgeEvidenceCitation, ...]
    claim_summaries: tuple[str, ...]
    conflicted_claim_ids: tuple[str, ...]
    potential_conflicted_claim_ids: tuple[str, ...]
    reason: str = ""


class PrepareKnowledgeDeleteArguments(_StrictModel):
    target_knowledge_item_id: str = Field(min_length=1)
    reason: str = Field(min_length=1, max_length=1_000)


ActionProposal = ToolCallProposal | AgentDelegationProposal


class FinalMessage(_StrictModel):
    """The writer owns ordered answer text and its evidence references."""

    kind: Literal["final_message"] = "final_message"
    disposition: Literal["answer", "clarification_required", "limitation", "failed"]
    segments: tuple[ConversationAnswerSegment, ...] = Field(min_length=1)

    @property
    def message(self) -> str:
        """Render the sole canonical body; never serialize a writable duplicate."""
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


class RequestClarificationArguments(_StrictModel):
    question: str = Field(min_length=1, max_length=2_000, pattern=r"\S")


class ClarificationInvocation(RequestClarificationArguments):
    call_id: str = Field(min_length=1)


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


class ContinueTurnProposal(_StrictModel):
    """Continue required work through actions, a coordination boundary, or both."""

    kind: Literal["continue_turn"] = "continue_turn"
    actions: tuple[ActionProposal, ...] = ()
    working_plan: WorkingPlanProposal | None = None
    wait_for_user: bool = False
    message: str = Field(default="", max_length=4_000)
    working_plan_call_id: str | None = Field(default=None, min_length=1)
    goal_maintenance: GoalMaintenanceInvocation | None = None
    goal_read: GoalReadInvocation | None = None

    @model_validator(mode="after")
    def _action_ids_are_unique(self) -> "ContinueTurnProposal":
        action_ids = [action.action_id for action in self.actions]
        if len(action_ids) != len(set(action_ids)):
            raise ValueError("actions in one turn require unique action_id values")
        return self


class EffectiveToolCapability(_StrictModel):
    name: str
    description: str
    input_schema: dict[str, Any]
    strict: bool = True
    model_integer_string_fields: tuple[str, ...] = ()
    read_only: bool
    planning_safe: bool
    safely_retryable: bool
    emits_verified_artifact: bool = False


class EffectiveAgentCapability(_StrictModel):
    agent_id: str
    description: str
    task_types: tuple[str, ...] = ()
    allowed_operations: tuple[str, ...] = ()


class EffectiveCapabilities(_StrictModel):
    """Transient projection from registries and current availability."""

    tools: tuple[EffectiveToolCapability, ...] = ()
    agents: tuple[EffectiveAgentCapability, ...] = ()


class ActionProtocolDiagnostic(_StrictModel):
    field_path: str
    error_type: str


OFFLOADED_OUTPUT_REFETCH = "offloaded_output_refetch"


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

    @model_serializer(mode="wrap")
    def serialize_artifact_recovery(self, handler):
        value = handler(self)
        if self.artifact_recovery_ref is None:
            value.pop("artifact_recovery_ref", None)
        return value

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

    @model_serializer(mode="wrap")
    def serialize_evidence_boundary(self, handler):
        serialized = handler(self)
        if self.evidence_eligible:
            serialized.pop("evidence_eligible", None)
        if self.skill_scripts is None:
            serialized.pop("skill_scripts", None)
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
    skill_scripts: PublishedSkillScripts | None = None
    plan_step_id: str | None = Field(default=None, min_length=1, max_length=100)
    execution_request_digest: str | None = Field(
        default=None,
        min_length=64,
        max_length=64,
        description=(
            "Canonical digest of the admitted tool name and arguments that produced "
            "this observation. It identifies an exact retry; it is not authorization."
        ),
    )


class ArtifactSourceInput(_StrictModel):
    """Readable metadata only; no source line has been returned by this input."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["artifact_source"] = "artifact_source"
    resource: ArtifactResourceItem


class _AcceptedToolRequest(_StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    action_id: str = Field(min_length=1)
    execution_scope: ExecutionScope
    request_digest: ContentDigest
    plan_step_id: str | None = None
    goal_ref: AnalysisGoalRef | None = None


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
    tool_name: str = Field(min_length=1)
    request_digest: ContentDigest


class RunExecutionBudget(_StrictModel):
    """Read-only projection of the run's existing execution facts and reservations."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    consumed_seconds: float = Field(ge=0, allow_inf_nan=False)
    remaining_seconds: float = Field(ge=0, allow_inf_nan=False)
    unsettled_action_ids: tuple[str, ...] = ()


InteractionInput = (
    DecisionFeedback
    | ActionObservation
    | SubmittedFinal
    | ArtifactSourceInput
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


class ConversationKnowledgeSaveCommand(_StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    command_id: str
    action_id: str
    turn_id: TurnId
    tenant_id: str
    owner_id: str
    user_id: str
    source_message_indexes: tuple[int, ...] = Field(min_length=1)
    messages: tuple[ConversationMessage, ...] = Field(min_length=1)
    policy_revision: str = "conversation-knowledge-save-v1"
    command_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @model_validator(mode="after")
    def _only_user_messages_are_frozen(self) -> "ConversationKnowledgeSaveCommand":
        if any(message.role != "user" for message in self.messages):
            raise ValueError("knowledge save command can freeze only user messages")
        return self


class ConversationKnowledgeSaveReceipt(_StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    receipt_id: str = Field(default_factory=lambda: f"ksr_{uuid4().hex[:16]}")
    command_id: str
    command_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmation_ref: str = Field(min_length=1)
    artifact_id: str
    claim_ids: tuple[str, ...] = ()
    knowledge_item_ids: tuple[str, ...] = ()
    user_claim_count: int = Field(ge=0)
    executed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ConversationKnowledgeSaveOperation(_StrictModel):
    command: ConversationKnowledgeSaveCommand
    status: Literal["awaiting_confirmation", "rejected", "executed"]
    receipt: ConversationKnowledgeSaveReceipt | None = None

    @model_validator(mode="after")
    def _receipt_matches_terminal_state(self) -> "ConversationKnowledgeSaveOperation":
        if (self.status == "executed") != (self.receipt is not None):
            raise ValueError("only an executed knowledge save operation has a receipt")
        if self.receipt is not None and (
            self.receipt.command_id != self.command.command_id
            or self.receipt.command_digest != self.command.command_digest
        ):
            raise ValueError("knowledge save receipt is not bound to its command")
        return self


class PersonalKnowledgeCandidate(_StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    knowledge_item_id: str = Field(min_length=1)
    title: str
    summary: str = ""
    state: Literal["active", "conflicted", "deprecated"]


class KnowledgeDeleteConfirmation(_StrictModel):
    """Response-only wrapper around the canonical lifecycle operation."""

    kind: Literal["knowledge_delete"] = "knowledge_delete"
    operation: KnowledgeDeleteOperationView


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
    operation: Literal["working_plan", "read_working_plan", "answer_result", "knowledge_save", "knowledge_delete", "maintain_goal",
                       "read_current_goal", "request_clarification"]
    status: Literal["accepted", "deferred", "prepared"]
    plan_id: str | None = None
    plan_revision: int | None = Field(default=None, ge=1)
    working_plan_snapshot: ConversationWorkingPlan | None = None
    plan_waiting: bool = False
    plan_review_message: str | None = Field(default=None, min_length=1)
    operation_ref: str | None = None

    @model_validator(mode="after")
    def _bound_control_fact(self):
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
        if self.status == "prepared":
            if self.operation not in ("knowledge_save", "knowledge_delete") or self.operation_ref is None:
                raise ValueError("prepared operation requires its canonical operation reference")
        elif self.operation_ref is not None:
            raise ValueError("operation reference is only valid for a prepared business operation")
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


class ModelDecisionRecord(_StrictModel):
    """Journal-owned invocation and actual responses, including invalid output."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    invocation_id: str = Field(min_length=1)
    operation: str = Field(min_length=1)
    request: ModelRequestReference
    step_no: int | None = Field(default=None, ge=1, validation_alias=AliasChoices("step_no", "turn_index"))
    input_start: int = Field(ge=0)
    response_refs: tuple[ModelResponseReference, ...] = ()
    assistant: ModelAssistantMessage | None = None
    protocol_exchanges: tuple[ModelToolExchange, ...] = ()
    dispositions: tuple[ModelCallDisposition, ...] = ()
    blocked_by: HistoryItemKey | None = None
    status: Literal["pending", "decoded", "invalid", "failed"] = "pending"
    diagnostics: str | None = None
    consumed: bool = False

    @model_validator(mode="after")
    def _original_references_are_bound(self):
        if self.request.invocation_id != self.invocation_id or self.request.operation != self.operation:
            raise ValueError("model request reference is bound to another invocation")
        if self.request.kind == "tool_calling":
            if self.step_no is None and not (self.consumed and not self.response_refs):
                raise ValueError("a main model decision must be registered as a Step")
        elif self.step_no is not None:
            raise ValueError("only a main model decision belongs to a Step")
        if len({ref.attempt_id for ref in self.response_refs}) != len(self.response_refs):
            raise ValueError("model response references repeat an attempt identity")
        if any(ref.invocation_id != self.invocation_id or ref.sequence != index
               for index, ref in enumerate(self.response_refs)):
            raise ValueError("model response references are not in committed sequence")
        return self


class ActionGoalBinding(_StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    action_id: str
    goal_ref: AnalysisGoalRef
    request_digest: ContentDigest
    input_refs: tuple[ResourceRef, ...]
    prompt_version: str


class ActionGoalReview(_StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    binding: ActionGoalBinding
    judgment: ActionGoalJudgment

    @model_validator(mode="after")
    def judgment_matches_action(self) -> ActionGoalReview:
        if self.binding.action_id != self.judgment.action_id:
            raise ValueError("action goal judgment does not match its action")
        return self


class InteractionTrace(_StrictModel):
    action_goal_reviews: tuple[ActionGoalReview, ...] = ()
    goal_compliance_history_compacted_through: int = Field(default=0, ge=0, validation_alias=AliasChoices(
        "goal_compliance_history_compacted_through", "action_goal_history_compacted_through"))
    goal_operations: tuple[GoalOperationRecord, ...] = ()
    answer_protocol_version: AnswerProtocolVersion | None = None
    answer_result_binding: AnswerResultConfig | None = None
    feature_flags_binding: FeatureFlags = Field(default_factory=FeatureFlags)
    tool_profile_binding: ConversationToolProfile = Field(default_factory=ConversationToolProfile)
    skill_scope_digest: ContentDigest | None = None
    goal_mode: ConversationGoalMode = ConversationGoalMode.ENABLED
    history_compaction: HistoryCompactionCheckpoint | None = None
    history_tool_pruning: tuple[HistoryToolPruningBoundary, ...] = ()
    verification_history_compactions: tuple[VerificationHistoryCheckpoint, ...] = Field(default=(), max_length=2)
    revision: int = Field(default=1, ge=1)
    turn_id: TurnId
    session_id: SessionId
    principal: AuthenticatedPrincipal
    messages: tuple[ConversationMessage, ...]
    steering: tuple[TurnSteering, ...] = ()
    input_artifact_refs: tuple[ResourceRef, ...] = ()
    accepted_tool_requests: tuple[AcceptedToolRequest, ...] = ()
    # None identifies snapshots written before this dispatch checkpoint existed.
    mcp_write_dispatches: tuple[MCPWriteDispatch, ...] | None = None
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
    final_message: FinalMessage | None = None
    knowledge_save_operation: ConversationKnowledgeSaveOperation | None = None
    knowledge_delete_command_ref: str | None = None
    workspace_changes: tuple[WorkspaceChangeOperation, ...] = ()
    working_plan: ConversationWorkingPlan | None = None

    @model_validator(mode="before")
    @classmethod
    def read_retired_metadata(cls, value):
        if not isinstance(value, dict):
            return value
        fields = {key: item for key, item in value.items() if key != "review_criteria"}
        flags = fields.get("feature_flags_binding")
        if isinstance(flags, dict):
            fields["feature_flags_binding"] = {key: item for key, item in flags.items()
                                               if key not in {"interaction_intent_classification", "low_budget_warning"}}
        return fields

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
        return tuple(record for record in self.model_decisions if record.step_no is not None and record.response_refs)

    def goal_messages(self, *, step: int | None = None) -> tuple[ConversationMessage, ...]:
        return self.messages + tuple(
            ConversationMessage(role="user", content=item.text)
            for item in self.steering if step is None or item.after_step < step
        )

    @property
    def current_step_no(self) -> int:
        """Step whose response owns the current decision, or zero before any response."""
        return next((record.step_no for record in reversed(self.model_decisions)
                     if record.step_no is not None and record.response_refs), 0)

    @property
    def bash_profile_digest(self) -> ContentDigest | None:
        return self.bash_authorization_digest or self.deployment_digest

    @property
    def first_goal_operation(self) -> GoalOperationRecord | None:
        return next((item for item in self.goal_operations if item.operation != "read"), None)

    @model_validator(mode="after")
    def execution_authorization_is_bound(self) -> InteractionTrace:
        kinds = tuple(item.kind for item in self.verification_history_compactions)
        if len(kinds) != len(set(kinds)):
            raise ValueError("verification history has duplicate responsibility checkpoints")
        steps = [record.step_no for record in self.model_decisions if record.step_no is not None]
        if steps != sorted(set(steps)) or any(record.input_start > len(self.inputs) for record in self.model_decisions):
            raise ValueError("native decision history is out of order or outside committed interaction facts")
        if self.bash_authorization_digest is not None:
            if self.deployment_digest is not None:
                raise ValueError("同一运行不能同时绑定通用分析和检索部署")
            if self.run_deadline_at is None or self.max_execution_seconds is None:
                raise ValueError("Bash授权必须绑定截止及执行总额度")
        return self


class ConversationTurnView(_StrictModel):
    resources: tuple[ArtifactResourceItem, ...] = ()
    turn_id: TurnId
    session_id: SessionId
    disposition: Literal[
        "answer",
        "clarification_required",
        "confirmation_required",
        "plan_ready",
        "limitation",
        "failed",
    ]
    message: ConversationMessage
    pending_confirmation: (
        ConversationKnowledgeSaveOperation | KnowledgeDeleteConfirmation | WorkspaceChangeConfirmation | None
    ) = None
    working_plan: ConversationWorkingPlan | None = None


__all__ = [
    "ActionObservation",
    "ActionProposal",
    "AgentDelegationProposal",
    "CommittedUsage",
    "ContinueTurnProposal",
    "ConversationInteractionMode",
    "ConversationMessage",
    "ConversationWorkingPlan",
    "ConversationWorkingPlanStep",
    "ConversationTurnView",
    "ConversationKnowledgeSaveCommand",
    "ConversationKnowledgeSaveOperation",
    "ConversationKnowledgeSaveReceipt",
    "DecisionFeedback",
    "EffectiveAgentCapability",
    "EffectiveCapabilities",
    "EffectiveToolCapability",
    "FinalMessage",
    "InteractionTrace",
    "LoopBudgetPolicy",
    "KnowledgeDeleteConfirmation",
    "KnowledgeSaveArguments",
    "KnowledgeSaveSelection",
    "ListPersonalKnowledgeArguments",
    "SearchPersonalKnowledgeArguments",
    "PersonalKnowledgeEvidenceCitation",
    "PersonalKnowledgeEvidenceSnapshot",
    "PrepareKnowledgeDeleteArguments",
    "ToolCallProposal",
    "TurnContextComposition",
    "WorkingPlanProposal",
    "WorkingPlanStepProposal",
    "PersonalKnowledgeCandidate",
]
