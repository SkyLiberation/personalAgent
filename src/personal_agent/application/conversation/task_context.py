"""Resolve the task inputs shared by tool admission and model decisions."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .analysis_tasks import task_observations, task_traces
from .artifact_sources import input_resource_refs
from .journal import InMemoryInteractionJournal
from .model_history import prior_analysis_turns
from .models import (
    ActionObservation,
    ArtifactSourceInput,
    EffectiveCapabilities,
    InteractionInput,
    InteractionTrace,
)
from .session_tools import SessionTools


@dataclass(frozen=True, slots=True)
class TaskContext:
    journal: InMemoryInteractionJournal
    tools: SessionTools

    def effective_capabilities(self, *, run_ref: str, source_platform: str) -> EffectiveCapabilities:
        trace = self.journal.get(run_ref)
        receipts = self.task_inputs(self.task_turns(run_ref), trace.inputs)
        return self.tools.capabilities(trace, source_platform,
            (item for item in receipts if isinstance(item, ActionObservation)))

    def task_inputs(
        self, previous: tuple[InteractionTrace, ...], inputs: Sequence[InteractionInput],
    ) -> tuple[InteractionInput, ...]:
        inherited = [*task_observations(previous)]
        known_refs = set(input_resource_refs(inputs))
        for source in previous:
            for item in source.inputs:
                if isinstance(item, ArtifactSourceInput) and item.resource.resource_ref not in known_refs:
                    inherited.append(item)
                    known_refs.add(item.resource.resource_ref)
        current_ids = {item.action_id for item in inputs if isinstance(item, ActionObservation)}
        return (*(item for item in inherited
                  if not isinstance(item, ActionObservation) or item.action_id not in current_ids), *inputs)

    def task_turns(self, run_ref: str) -> tuple[InteractionTrace, ...]:
        trace = self.journal.get(run_ref)
        return prior_analysis_turns(trace, task_traces(trace, self.journal))
