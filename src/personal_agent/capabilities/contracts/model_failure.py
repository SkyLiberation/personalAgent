"""Facts reported for one provider attempt and the execution decision that follows."""

from datetime import UTC, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


ProviderFailureReason = Literal[
    "quota_exhausted", "authentication", "rate_limit", "timeout", "connection",
    "temporarily_unavailable", "context_overflow", "content_rejected", "invalid_request",
    "rejected", "unknown_result", "transport_error",
]

ModelRetryStop = Literal[
    "terminal_failure", "retry_budget_exhausted", "retry_delay_exceeds_policy", "deadline_exceeded",
]


class ProviderFailure(BaseModel):
    """Provider-neutral, non-secret evidence from one attempted dispatch."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    reason: ProviderFailureReason
    attempt_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    observed_at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC))
    status_code: int | None = Field(default=None, ge=100, le=599)
    retry_after_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class ModelRetryPlan(BaseModel):
    """Resume the same protocol request no earlier than the persisted instant."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    failure: ProviderFailure
    retry_at: AwareDatetime

    @model_validator(mode="after")
    def _has_dispatch_predecessor(self):
        if self.failure.attempt_id is None or self.retry_at < self.failure.observed_at:
            raise ValueError("retry plan requires its failed attempt and a valid deadline")
        return self


class ModelRetryPending(RuntimeError):
    """The invocation owner must persist the plan and release its writer."""

    def __init__(self, plan: ModelRetryPlan) -> None:
        self.plan = plan
        super().__init__(f"model retry for {plan.failure.attempt_id} after {plan.retry_at.isoformat()}")
