"""Non-authoritative history view, bound to immutable journal and Artifact facts."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from personal_agent.application.artifacts.models import ContentDigest
from personal_agent.kernel.contracts.resource import ResourceRef


class HistoryItemKey(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: str
    action_id: str
    decision_turn: int | None = None


class HistorySummary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    working_summary: str = Field(min_length=1, max_length=20_000)


class HistoryToolPruningBoundary(BaseModel):
    """A main decision prefix eligible for the shorter tool-result projection."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    run_ref: str = Field(min_length=1)
    through_step: int = Field(ge=1)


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
