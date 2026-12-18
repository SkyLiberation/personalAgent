"""Resolve the task inputs shared by tool admission and model decisions."""

from __future__ import annotations

from collections.abc import Sequence

from .analysis_tasks import task_observations, task_traces
from .artifact_sources import input_resource_refs
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData
from .model_history import prior_analysis_turns
from .models import (
    ActionObservation,
    ArtifactSourceInput,
    InteractionInput,
    InteractionTrace,
)


def task_inputs(
    previous: tuple[InteractionTrace, ...], inputs: Sequence[InteractionInput],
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


def task_turns(journal: ReadonlySessionData, run_ref: str) -> tuple[InteractionTrace, ...]:
    trace = journal.get(run_ref)
    return prior_analysis_turns(trace, task_traces(trace, journal))
