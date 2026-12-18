"""Contracts for model-history edits and immutable request provenance."""
from hashlib import sha256
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from personal_agent.application.artifacts.models import ContentDigest
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import TurnId


class HistoryItemKey(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: str
    action_id: str
    decision_turn: int | None = None


class HistorySummary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    working_summary: str = Field(min_length=1, max_length=20_000)


class HistoryRunCoverage(BaseModel):
    """One exact, complete decision prefix on the visible conversation branch."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    run_ref: str = Field(min_length=1)
    through_turn: int = Field(ge=1)
    includes_final: bool
    source_digest: ContentDigest


class HistoryCompactionCheckpoint(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["history_compaction"] = "history_compaction"
    run_ref: str
    source_revision: int = Field(ge=1)
    source_digest: ContentDigest
    sources: tuple[HistoryRunCoverage, ...] = Field(min_length=1)
    snapshot_ref: ResourceRef
    snapshot_digest: ContentDigest
    prior_snapshot_refs: tuple[ResourceRef, ...] = ()
    working_summary: str = Field(min_length=1, max_length=20_000)
    prompt_version: str
    model: str
    response_id: str | None
    response_digest: ContentDigest
    previous_checkpoint_digest: ContentDigest | None = None

class HistoryNode(BaseModel):
    """A stable slot in a committed Turn, or a replacement created by a later revision."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    turn_id: TurnId
    kind: Literal["user", "steer", "question_answer", "goal_command", "answer", "assistant", "result", "summary", "placeholder", "feedback"]
    step_no: int | None = Field(default=None, ge=0)
    call_id: str | None = None
    ordinal: int = Field(default=0, ge=0)
    created_revision: int = Field(default=0, ge=0)

    @property
    def id(self) -> str:
        return sha256(self.model_dump_json().encode()).hexdigest()


class HistoryPrune(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    target: HistoryNode
    replacement: HistoryNode
    source_digest: ContentDigest
    shortened_digest: ContentDigest
    shortened_text: str = Field(min_length=1, max_length=8192)


class HistorySummaryLayout(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    node: HistoryNode
    targets: tuple[HistoryNode, ...]
    sources: tuple[HistoryNode, ...]
    answer_slots: tuple[str, ...]
    partial_turn: str | None = None
    checkpoint: HistoryCompactionCheckpoint


class HistoryActivation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    predecessor: ContentDigest
    revision: int = Field(ge=2)
    pruning: tuple[HistoryPrune, ...] = ()
    summary: HistorySummaryLayout | None = None


class HistoryTurnPosition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    turn_id: TurnId
    revision: int = Field(ge=1)


HistoryBlockRole = Literal["source", "tool_result", "tool_feedback", "protocol_repair", "summary_body"]


class HistoryBlockBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    section: Literal["messages", "model_history"]
    index: int = Field(ge=0)
    part: str | None = Field(default=None, pattern=r"^(assistant|(result|context|feedback):[0-9]+)$")
    sources: tuple[HistoryNode, ...] = Field(min_length=1)
    role: HistoryBlockRole = "source"


class PromptSpan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    index: int = Field(ge=1)
    start: int = Field(ge=0)
    length: int = Field(ge=1)
    digest: ContentDigest


class PromptLayout(BaseModel):
    """Coordinates into the registered request, without a second copy of the prompt."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    visibility: ContentDigest
    system_version: str = Field(min_length=1)
    step_versions: tuple[str, ...]
    context: PromptSpan | None


class InvocationHistoryBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    position: tuple[HistoryTurnPosition, ...]
    context_origins: tuple[HistoryTurnPosition, ...] = ()
    activation_digest: ContentDigest
    blocks: tuple[HistoryBlockBinding, ...]
    prompt: PromptLayout | None = None
