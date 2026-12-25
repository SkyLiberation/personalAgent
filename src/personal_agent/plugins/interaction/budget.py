"""Opt-in cumulative quotas for one preset. Usage lives in the journal."""

from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

from personal_agent.application.conversation.deferred_results import DeferredBudgetLimits
from personal_agent.application.conversation.execution_resources import ExecutionResources, tighter
from personal_agent.application.conversation.models import (
    CommittedUsage, DecisionFeedback, InteractionTrace, ToolCallProposal,
)
from personal_agent.application.conversation.resource_policy import ResourcePolicy
from personal_agent.kernel.config import Settings
from personal_agent.kernel.config_models import InteractionLoopConfig
from personal_agent.application.bash_execution.models import BashExecutionAuthorization
from personal_agent.plugins.core.session_data.deferred_journal import (
    DeferredConversationJournal,
)
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData

CONTEXT_TOOL_CALL_LIMIT_REJECTED_TEXT = 'This call exceeded the ordinary tool-call limit for this turn and was not executed.'

CONTEXT_TOOL_CALL_LIMIT_REPAIR = (
    'Use the available results from this batch. If no tool calls remain, answer directly and '
    'explain gaps in the evidence.'
)


class BudgetConfig(BaseModel):
    """Optional tighter ceilings. An omitted field inherits the deployment setting."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    max_model_turns: int | None = Field(default=None, ge=1)
    max_tool_calls: int | None = Field(default=None, ge=0)
    max_agent_calls: int | None = Field(default=None, ge=0)
    max_total_tokens: int | None = Field(default=None, ge=1)
    max_concurrency: int | None = Field(default=None, ge=1)

    def restrict(self, ceiling: InteractionLoopConfig) -> InteractionLoopConfig:
        limits = self.model_dump(exclude_none=True)
        for field, value in limits.items():
            maximum = getattr(ceiling, field)
            if maximum is not None and value > maximum:
                raise ValueError(f"预算插件的 {field} 超出部署上限")
        return ceiling.model_copy(update=limits)


@dataclass(frozen=True, kw_only=True)
class BudgetPlugin(ExecutionResources):
    limits: InteractionLoopConfig

    def _token_limit(self, trace: InteractionTrace) -> int | None:
        return tighter(self.limits.max_total_tokens, super()._token_limit(trace))

    def _step_limit(self, trace: InteractionTrace) -> int | None:
        return tighter(self.limits.max_model_turns, super()._step_limit(trace))

    def deferred_limits(self, trace: InteractionTrace) -> DeferredBudgetLimits:
        limits = super().deferred_limits(trace)
        return limits.model_copy(update={
            "max_total_activations": tighter(limits.max_total_activations, self.limits.max_agent_calls),
            "max_tool_calls": self.limits.max_tool_calls,
        })

    def _tool_limit(self, trace: InteractionTrace) -> int | None:
        inherited = trace.job_result.remaining_tool_calls if trace.job_result else None
        return tighter(self.limits.max_tool_calls, inherited)

    def tools_available(self, trace: InteractionTrace, usage: CommittedUsage) -> bool:
        limit = self._tool_limit(trace)
        return limit is None or usage.tool_calls < limit

    def allocate(self, trace: InteractionTrace, usage: CommittedUsage,
                 actions: Sequence[ToolCallProposal]) -> tuple[list[ToolCallProposal], list[DecisionFeedback]]:
        limit = self._tool_limit(trace)
        available = len(actions) if limit is None else max(0, limit - usage.tool_calls)
        denied = [DecisionFeedback(
            action_id=action.action_id, reason_code="budget_exhausted",
            message=CONTEXT_TOOL_CALL_LIMIT_REJECTED_TEXT,
            immutable_fields=("action_id",),
            required_repair=CONTEXT_TOOL_CALL_LIMIT_REPAIR,
            disposition="fail_closed",
        ) for action in actions[available:]]
        return list(actions[:available]), denied


def budget(settings: Settings, config: BudgetConfig, journal: ReadonlySessionData, deliveries: DeferredConversationJournal,
           bash_authorization: BashExecutionAuthorization | None) -> ResourcePolicy:
    limits = config.restrict(settings.interaction_loop)
    return BudgetPlugin(limits=limits, parallelism=limits.max_concurrency, config=settings.deferred_work,
                        journal=journal, deliveries=deliveries, bash_authorization=bash_authorization)
