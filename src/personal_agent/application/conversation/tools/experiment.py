from __future__ import annotations

from personal_agent.application.retrieval_experiment.models import (
    ExperimentToolArgs,
)

from personal_agent.plugins.core.tools.durable_tools import (
    DurableToolPolicy,
    admission_fields,
    require_execution_budget,
)
from ..models import InteractionTrace
from ..records import AcceptedExperimentToolRequest, AcceptedToolRequest
from ..todo import TodoItemRef
from personal_agent.plugins.core.tools.step import ToolStepCall


class ExperimentPolicy(DurableToolPolicy):
    name = "retrieval_experiment"

    def prepare(self, call: ToolStepCall, todo_item: TodoItemRef | None) -> AcceptedExperimentToolRequest:
        args = ExperimentToolArgs.model_validate(call.action.arguments, context=self._prompts)
        return AcceptedExperimentToolRequest(**admission_fields(call, args, todo_item), arguments=args)

    def freeze(self, trace: InteractionTrace, request: AcceptedToolRequest) -> AcceptedToolRequest:
        require_execution_budget(trace, trace.deployment_digest)
        return request

    def has_execution_permission(self, trace: InteractionTrace | None) -> bool:
        return trace is not None and trace.deployment_digest is not None
