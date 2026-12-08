"""Per-Conversation extension points for preparing model context."""
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Protocol

from pydantic import BaseModel

from personal_agent.capabilities.contracts.model import ModelCapacityCheck, StructuredModelRequest, StructuredModelResponse
from personal_agent.kernel.contracts.resource import ResourceRef

from .model_history import LoopHistoryReader, read_loop_history
from .history_models import HistoryPrune, InvocationHistoryBinding
from .models import CommittedUsage, InteractionTrace, TurnContextComposition


@dataclass(frozen=True, slots=True)
class LoopDecisionProjection:
    request: StructuredModelRequest[BaseModel]
    composition: TurnContextComposition
    sources: tuple[InteractionTrace, ...]
    history: InvocationHistoryBinding
    candidate_prunes: tuple[HistoryPrune, ...]

    def with_capacity(self, capacity: ModelCapacityCheck | None, *,
                      history_input_pressure_tokens: int | None = None) -> "LoopDecisionProjection":
        return replace(self, composition=self.composition.model_copy(update={
            "capacity": capacity, "history_input_pressure_tokens": history_input_pressure_tokens,
        }))


class LoopDecisionBuilder(Protocol):
    def __call__(self, *, history_reader: LoopHistoryReader | None = None,
                 refresh_inputs: bool = False) -> LoopDecisionProjection: ...


DecisionCapacityMeter = Callable[[StructuredModelRequest[BaseModel]], ModelCapacityCheck | None]
BeforeDecision = Callable[[str, LoopDecisionBuilder, Callable[[], None], DecisionCapacityMeter], LoopDecisionProjection]
RecoverOverflow = Callable[[str, LoopDecisionBuilder, DecisionCapacityMeter, int, str | None], LoopDecisionProjection | None]
GenerateContextModel = Callable[
    [StructuredModelRequest[Any], str, InvocationHistoryBinding], StructuredModelResponse[Any],
]
RecordContextUsage = Callable[[CommittedUsage, StructuredModelResponse[Any]], CommittedUsage]


def prepare_decision_direct(
    run_ref: str, build: LoopDecisionBuilder, refresh: Callable[[], None], measure: DecisionCapacityMeter,
) -> LoopDecisionProjection:
    projection = build()
    return projection.with_capacity(measure(projection.request))


@dataclass(frozen=True, slots=True)
class ConversationContextHooks:
    before_decision: BeforeDecision = prepare_decision_direct
    read_history: LoopHistoryReader = read_loop_history
    validate_history_resource: Callable[[InteractionTrace, ResourceRef], None] | None = None
    recover_overflow: RecoverOverflow | None = None


class ContextHooksFactory(Protocol):
    def __call__(self, *, generate: GenerateContextModel,
                 record_usage: RecordContextUsage) -> ConversationContextHooks: ...
