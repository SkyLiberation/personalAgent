"""Per-Conversation extension points for preparing model context."""
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Protocol

from pluggy import HookimplMarker, HookspecMarker
from pydantic import BaseModel

from personal_agent.capabilities.contracts.model import (
    ModelCapacityCheck,
    StructuredModelRequest,
    StructuredModelResponse,
)
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import TurnId

from personal_agent.plugins.core.session.surface import SurfacePreview

from .history_models import HistoryPrune, InvocationHistoryBinding
from .model_history import SummaryProjector
from .models import CommittedUsage, InteractionTrace, TurnContextComposition

PROJECT = "personal_agent"
hookimpl = HookimplMarker(PROJECT)
hookspec = HookspecMarker(PROJECT)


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
    def __call__(self, *, preview: SurfacePreview = SurfacePreview(),
                 refresh_inputs: bool = False) -> LoopDecisionProjection: ...


DecisionCapacityMeter = Callable[[StructuredModelRequest[BaseModel]], ModelCapacityCheck | None]
GenerateContextModel = Callable[
    [StructuredModelRequest[Any], str, InvocationHistoryBinding], StructuredModelResponse[Any],
]
RecordContextUsage = Callable[[CommittedUsage, StructuredModelResponse[Any]], CommittedUsage]


@dataclass(frozen=True, slots=True)
class RequestPreparation:
    turn_id: TurnId
    build: LoopDecisionBuilder
    refresh: Callable[[], None]
    measure: DecisionCapacityMeter


@dataclass(frozen=True, slots=True)
class OverflowRecovery:
    turn_id: TurnId
    build: LoopDecisionBuilder
    measure: DecisionCapacityMeter
    baseline: int
    rejected_activation: str | None


class ContextPlugin(Protocol):
    @hookspec(firstresult=True)
    def prepare_decision(self, event: RequestPreparation) -> LoopDecisionProjection | None: ...

    @hookspec(firstresult=True)
    def recover_overflow(self, event: OverflowRecovery) -> LoopDecisionProjection | None: ...


@dataclass(frozen=True, slots=True)
class ConversationContextHooks:
    plugins: tuple[ContextPlugin, ...] = ()
    project_summary: SummaryProjector | None = None
    validate_history_resource: Callable[[InteractionTrace, ResourceRef], None] | None = None


class ContextHooksFactory(Protocol):
    def __call__(self, *, generate: GenerateContextModel,
                 record_usage: RecordContextUsage) -> ConversationContextHooks: ...
