from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Literal

from personal_agent.application.retrieval_experiment.models import (
    ExperimentActionReceipt,
    ExperimentCommand,
    ExperimentExecutionFact,
    ExperimentRecord,
    ExperimentToolArgs,
    PublishedExperimentResult,
)
from personal_agent.kernel.contracts.resource import ResourceRef

from .base import Admission, ProcessAdmission, ProcessProgress


class AcceptedExperimentToolRequest(ProcessAdmission):
    tool_name: Literal["retrieval_experiment"] = "retrieval_experiment"
    arguments: ExperimentToolArgs
    command: ExperimentCommand | None = None
    execution: ExperimentExecutionFact | None = None
    receipt: ExperimentActionReceipt | None = None

    def as_record(self) -> ExperimentRecord:
        return ExperimentRecord(action_id=self.action_id, request_digest=self.request_digest,
                                command=self.command, execution=self.execution, receipt=self.receipt)

    @property
    def published(self) -> tuple[ResourceRef, ...] | None:
        if (receipt := self.receipt) is None:
            return None
        frozen = (receipt.frozen_ref,) if receipt.frozen_ref else ()
        return (*receipt.result_refs, *receipt.diagnostic_refs, *frozen)

    def child_resources(self, read_text: Callable[[ResourceRef], str]) -> tuple[ResourceRef, ...]:
        if self.receipt is None:
            return ()
        refs: list[ResourceRef] = []
        for ref in self.receipt.result_refs:
            result = PublishedExperimentResult.model_validate_json(read_text(ref))
            refs.extend((
                result.raw_result_ref, result.rankings_ref, result.coverage_ref, result.metrics_ref,
                result.per_query_ref, result.corpus.resource_ref, result.queries.resource_ref,
            ))
        return tuple(refs)

    @property
    def retain_history(self) -> bool:
        return self.command is not None and (self.receipt is None or self.receipt_unknown)

    @property
    def receipt_status(self) -> str | None:
        return self.receipt.status if self.receipt is not None else None

    @property
    def process(self) -> ProcessProgress | None:
        if self.command is None:
            return None
        fact = self.execution
        return ProcessProgress(
            reserved=self.command.reserved_seconds,
            status=fact.status if fact is not None else None,
            elapsed=fact.elapsed_seconds if fact else None,
        )


def experiment_records(requests: Iterable[Admission]) -> tuple[ExperimentRecord, ...]:
    return tuple(item.as_record() for item in requests if isinstance(item, AcceptedExperimentToolRequest)
                 and (item.command is not None or item.receipt is not None))
