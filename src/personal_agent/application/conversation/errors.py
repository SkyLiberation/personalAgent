"""Stable application errors exposed by Conversation use cases."""

from typing import Any, Literal, TypeAlias

from pydantic import BaseModel, ConfigDict

from personal_agent.capabilities.contracts.model import (
    ModelActionKind,
    ProviderFailureDiagnostics,
    StructuredModelResponse,
    StructuredOutputFailureCode,
)
from personal_agent.capabilities.contracts.model_failure import ModelRetryPlan, ProviderFailureReason


ConversationFailureReason: TypeAlias = (
    StructuredOutputFailureCode
    | Literal[
        "provider_quota_exhausted", "provider_authentication", "provider_rate_limited", "provider_timeout",
        "provider_transport", "provider_temporarily_unavailable", "provider_context_overflow",
        "provider_content_rejected", "provider_invalid_request", "provider_rejected", "turn_stopped",
        "model_not_configured",
        "dependency_unavailable",
        "context_capacity_exceeded", "output_capacity_exceeded",
        "capacity_profile_mismatch", "capacity_payload_unsupported",
        "model_selection_unavailable", "history_exchange_unsupported",
        "run_deadline_exceeded", "model_token_budget_exhausted", "deferred_root_budget_exhausted",
        "runtime_failure",
    ]
)
ConversationFailureStage = Literal[
    "application_configuration",
    "application_dependency",
    "provider_request",
    "provider_structured_decode",
    "provider_action_decode",
    "application_action_decode",
    "model_capacity",
    "model_selection",
    "application_budget",
    "application_runtime",
    "application_persistence",
]


class ConversationFailureDetail(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    message: str
    reason_code: ConversationFailureReason
    failure_stage: ConversationFailureStage
    provider_status_code: int | None = None
    provider_response_complete: bool | None = None


_PROVIDER_FAILURE_MESSAGES: dict[ProviderFailureReason, tuple[ConversationFailureReason, str]] = {
    "quota_exhausted": ("provider_quota_exhausted", "模型服务的套餐额度已用尽，请检查提供方账户额度。"),
    "authentication": ("provider_authentication", "模型服务鉴权失败，请检查提供方凭证和权限。"),
    "rate_limit": ("provider_rate_limited", "模型服务暂时限流，请稍后重新提交任务。"),
    "timeout": ("provider_timeout", "模型服务响应超时。"),
    "connection": ("provider_transport", "与模型服务的连接中断。"),
    "transport_error": ("provider_transport", "模型服务通信失败。"),
    "unknown_result": ("provider_transport", "上次模型请求的结果未知。"),
    "temporarily_unavailable": ("provider_temporarily_unavailable", "模型服务暂时不可用。"),
    "context_overflow": ("provider_context_overflow", "模型服务报告输入超出上下文窗口。"),
    "content_rejected": ("provider_content_rejected", "模型服务拒绝了请求内容。"),
    "invalid_request": ("provider_invalid_request", "模型服务拒绝了请求参数。"),
    "rejected": ("provider_rejected", "模型服务拒绝了请求。"),
}


def provider_failure_message(reason: ProviderFailureReason) -> tuple[ConversationFailureReason, str]:
    return _PROVIDER_FAILURE_MESSAGES[reason]


class ConversationFailure(RuntimeError):
    """Stable public failure, bounded diagnostics and an internal billable response."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: ConversationFailureReason = "dependency_unavailable",
        failure_stage: ConversationFailureStage = "application_dependency",
        operation: str | None = None,
        provider_host: str | None = None,
        provider_status_code: int | None = None,
        provider_diagnostics: ProviderFailureDiagnostics | None = None,
        provider_response_complete: bool | None = None,
        action_name: str | None = None,
        action_kind: ModelActionKind | None = None,
        field_paths: tuple[str, ...] = (),
        error_types: tuple[str, ...] = (),
        response: StructuredModelResponse[Any] | None = None,
        prior_responses: tuple[StructuredModelResponse[Any], ...] = (),
    ) -> None:
        if len(field_paths) != len(error_types):
            raise ValueError("conversation diagnostic fields must align")
        self.reason_code = reason_code
        self.failure_stage = failure_stage
        self.operation = operation
        self.provider_host = provider_host
        self.provider_status_code = provider_status_code
        self.provider_diagnostics = provider_diagnostics
        self.provider_response_complete = provider_response_complete
        self.action_name = action_name
        self.action_kind = action_kind
        self.field_paths = field_paths
        self.error_types = error_types
        # Internal billable response; public diagnostics never serialize it.
        self.response = response
        self.prior_responses = prior_responses
        super().__init__(message)

    @property
    def public_detail(self) -> ConversationFailureDetail:
        return ConversationFailureDetail(message=str(self), reason_code=self.reason_code, failure_stage=self.failure_stage,
            provider_status_code=self.provider_status_code, provider_response_complete=self.provider_response_complete)


class ConversationOperationNotFound(LookupError):
    pass


class ConversationOperationConflict(RuntimeError):
    pass


class ConversationOriginalMissing(ConversationOperationConflict):
    """A committed reference exists but its original bytes are unavailable."""


class ConversationTurnBlocked(ConversationOperationConflict):
    def __init__(self, turn_id: str) -> None:
        super().__init__("请先恢复或处理该会话的未完成轮次")
        self.turn_id = turn_id


class ConversationWriterBusy(ConversationOperationConflict):
    pass


class ConversationTurnPending(RuntimeError):
    """A submitted turn is recorded but has no result to return yet."""


class ConversationModelRetryWaiting(ConversationTurnPending):
    def __init__(self, plan: ModelRetryPlan, turn_id: str, session_id: str) -> None:
        self.plan, self.turn_id, self.session_id = plan, turn_id, session_id
        super().__init__("模型请求等待重试")


class ModelPredecessorResponseAvailable(RuntimeError):
    """A completed predecessor takes priority over acquiring a new dispatch."""


class ConversationSteeringPending(RuntimeError):
    """The original turn received a supplement before its terminal commit."""


class ConversationDeferredPending(RuntimeError):
    """The original turn still has deferred work or unread results."""

    def __init__(self, *, unread: bool) -> None:
        super().__init__("后台结果尚未交付到原轮次")
        self.unread = unread


class ConversationInputError(ValueError):
    """An explicitly rejected caller input, distinct from Runtime invariants."""


__all__ = [
    "ConversationInputError",
    "ConversationOperationConflict",
    "ConversationOriginalMissing",
    "ConversationOperationNotFound",
    "ConversationFailureStage",
    "ConversationFailure",
    "ConversationFailureReason",
]
