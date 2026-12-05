"""Public, caller-side lifecycle boundaries from committed Conversation facts."""

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from personal_agent.kernel.contracts.scope import TurnId
from personal_agent.kernel.llm_schemas import model_tool_wire_name

from ..models import ConversationTurnDisposition, InteractionTrace, ModelCallDisposition, ModelDecisionRecord
from ..workspace_changes import WorkspaceChangeOperation


class _Fact(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _ModelSource(_Fact):
    kind: Literal["model_preparing", "model_waiting"]
    step_no: int = Field(ge=1)
    invocation_id: str
    attempt_id: str | None


class _ToolSource(_Fact):
    kind: Literal["tool_processing"] = "tool_processing"
    step_no: int = Field(ge=1)
    invocation_id: str
    call_id: str


ActivitySource = Annotated[_ModelSource | _ToolSource, Field(discriminator="kind")]


class ActivityChange(_Fact):
    kind: Literal["activity"] = "activity"
    turn_id: TurnId
    revision: int = Field(ge=1)
    transition: Literal["started", "settled"]
    source: ActivitySource


class _ActiveModel(_ModelSource):
    revision: int = Field(ge=1)


class _ActiveTool(_ToolSource):
    revision: int = Field(ge=1)
    name: str


ActiveActivity = Annotated[_ActiveModel | _ActiveTool, Field(discriminator="kind")]
ApprovalKind = Literal["plan", "workspace"]
ActivityState = Literal["pending", "approval", "waiting_results", "finished"]


class TurnActivity(_Fact):
    state: ActivityState
    approvals: tuple[ApprovalKind, ...] = ()
    active: tuple[ActiveActivity, ...] = ()


@dataclass(frozen=True, slots=True)
class TurnActivityFacts:
    trace: InteractionTrace
    waiting: bool
    deferred_closed: bool

    @property
    def workspace_approval(self) -> WorkspaceChangeOperation | None:
        if self.trace.final_message is not None:
            return None
        return next((item for item in self.trace.workspace_changes
                     if item.receipt is None and not item.dispatching and not item.outcomes), None)

    @property
    def plan_review(self) -> ModelCallDisposition | None:
        return self.trace.pending_plan_review

    @property
    def disposition(self) -> ConversationTurnDisposition | Literal["pending"]:
        if self.trace.final_message is not None:
            return self.trace.final_message.disposition
        if self.workspace_approval is not None:
            return "confirmation_required"
        changes = self.trace.workspace_changes
        if changes and (receipt := changes[-1].receipt) is not None and receipt.status != "applied":
            return "limitation"
        if self.plan_review is not None:
            return "plan_ready"
        if self.deferred_closed:
            return "limitation"
        return "waiting_results" if self.waiting else "pending"

    @property
    def state(self) -> ActivityState:
        disposition = self.disposition
        if disposition in ("plan_ready", "confirmation_required"):
            return "approval"
        if disposition in ("pending", "waiting_results"):
            return disposition
        return "finished"

    def active_sources(self) -> dict[_ModelSource | _ToolSource, str | None]:
        if self.state == "finished":
            return {}
        if (preparing := self.trace.preparing_model_step) is not None:
            source = _ModelSource(kind="model_preparing", step_no=preparing.step_no,
                                  invocation_id=preparing.invocation_id, attempt_id=None)
            return {source: None}
        record = next((item for item in reversed(self.trace.model_decisions) if item.step_no is not None), None)
        if record is None or record.consumed:
            return {}
        sources: dict[_ModelSource | _ToolSource, str | None] = {}
        if (model := _model_activity(record)) is not None:
            sources[model] = None
        for interval in record.tool_intervals:
            if interval.accepted and interval.settled_at is None:
                source = _ToolSource(step_no=record.step_no, invocation_id=record.invocation_id, call_id=interval.call_id)
                sources[source] = model_tool_wire_name(interval.tool_name) if interval.tool_name else "tool"
        return sources

    def view(self) -> TurnActivity:
        approvals: list[ApprovalKind] = []
        if self.state != "finished":
            if self.workspace_approval is not None:
                approvals.append("workspace")
            if self.plan_review is not None:
                approvals.append("plan")
        active = tuple(
            _ActiveModel(**source.model_dump(), revision=self.trace.revision)
            if isinstance(source, _ModelSource)
            else _ActiveTool(**source.model_dump(), revision=self.trace.revision, name=name)
            for source, name in self.active_sources().items()
        )
        return TurnActivity(state=self.state, approvals=tuple(approvals), active=active)


def _model_activity(record: ModelDecisionRecord) -> _ModelSource | None:
    if record.step_no is None:
        return None
    latest = record.attempts[-1] if record.attempts else None
    if latest is None and record.status != "pending":
        return None
    kind = "model_preparing"
    attempt_id = None
    if latest is not None:
        if (latest.caller_timed_out or latest.transport_error is not None or latest.original_write_failed
                or latest.decode_status is not None
                or any(ref.attempt_id == latest.attempt_id for ref in record.response_refs)):
            return None
        if latest.dispatched:
            kind, attempt_id = "model_waiting", latest.attempt_id
        elif len(record.attempts) > 1:
            attempt_id = latest.attempt_id
    return _ModelSource(kind=kind, step_no=record.step_no, invocation_id=record.invocation_id, attempt_id=attempt_id)


def activity_changes(before: TurnActivityFacts | None, after: TurnActivityFacts) -> tuple[ActivityChange, ...]:
    old = before.active_sources() if before is not None else {}
    new = after.active_sources()
    turn = after.trace
    return (
        *(ActivityChange(turn_id=turn.turn_id, revision=turn.revision, source=source, transition="settled")
          for source in old if source not in new),
        *(ActivityChange(turn_id=turn.turn_id, revision=turn.revision, source=source, transition="started")
          for source in new if source not in old),
    )
