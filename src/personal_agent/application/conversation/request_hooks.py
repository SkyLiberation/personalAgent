"""Per-Conversation extension points for preparing model context."""
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Protocol

from pydantic import BaseModel

from personal_agent.capabilities.contracts.model import ModelCapacityCheck, StructuredModelRequest, StructuredModelResponse
from personal_agent.capabilities.contracts.verification import VerificationContext
from personal_agent.kernel.contracts.resource import ResourceRef

from .model_history import LoopHistoryReader, read_loop_history
from .models import CommittedUsage, InteractionTrace, TurnContextComposition


@dataclass(frozen=True, slots=True)
class LoopDecisionProjection:
    request: StructuredModelRequest[BaseModel]
    composition: TurnContextComposition
    sources: tuple[InteractionTrace, ...]

    @property
    def pending_replay(self) -> bool:
        return any(not record.consumed and record.operation == self.request.operation
                   and record.request.consumer_key == self.request.consumer_key
                   for record in self.sources[-1].model_decisions)

    def with_capacity(self, capacity: ModelCapacityCheck | None) -> "LoopDecisionProjection":
        return replace(self, composition=self.composition.model_copy(update={"capacity": capacity}))


class LoopDecisionBuilder(Protocol):
    def __call__(self, *, history_reader: LoopHistoryReader | None = None,
                 refresh_inputs: bool = False) -> LoopDecisionProjection: ...


DecisionCapacityMeter = Callable[[StructuredModelRequest[BaseModel]], ModelCapacityCheck | None]
BeforeDecision = Callable[[str, LoopDecisionBuilder, Callable[[], None], DecisionCapacityMeter], LoopDecisionProjection]
GenerateContextModel = Callable[[StructuredModelRequest[Any], str], StructuredModelResponse[Any]]
RecordContextUsage = Callable[[CommittedUsage, StructuredModelResponse[Any]], CommittedUsage]


class PrepareGoalContext(Protocol):
    def __call__(self, trace: InteractionTrace, context: VerificationContext, *,
                 previous_turns: tuple[InteractionTrace, ...], task_id: str,
                 input_budget: int | None) -> VerificationContext: ...


def prepare_decision_direct(
    run_ref: str, build: LoopDecisionBuilder, refresh: Callable[[], None], measure: DecisionCapacityMeter,
) -> LoopDecisionProjection:
    projection = build()
    return projection if projection.pending_replay else projection.with_capacity(measure(projection.request))


@dataclass(frozen=True, slots=True)
class ConversationContextHooks:
    before_decision: BeforeDecision = prepare_decision_direct
    read_history: LoopHistoryReader = read_loop_history
    prepare_goal_context: PrepareGoalContext | None = None
    validate_history_resource: Callable[[InteractionTrace, ResourceRef], None] | None = None


class ContextHooksFactory(Protocol):
    def __call__(self, *, generate: GenerateContextModel,
                 record_usage: RecordContextUsage) -> ConversationContextHooks: ...
