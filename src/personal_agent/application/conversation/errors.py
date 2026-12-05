"""Stable application errors exposed by Conversation use cases."""

from typing import Any, Literal, TypeAlias

from personal_agent.capabilities.contracts.model import (
    ModelActionKind,
    ModelInvocationFailureCategory,
    ProviderFailureDiagnostics,
    StructuredModelResponse,
    StructuredOutputFailureCode,
)


ConversationFailureReason: TypeAlias = (
    ModelInvocationFailureCategory
    | StructuredOutputFailureCode
    | Literal[
        "model_not_configured",
        "dependency_unavailable",
        "context_capacity_exceeded", "output_capacity_exceeded",
        "capacity_profile_mismatch", "capacity_payload_unsupported",
        "model_selection_unavailable", "history_exchange_unsupported",
        "run_deadline_exceeded", "model_token_budget_exhausted",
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
        retryable: bool = False,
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
        self.retryable = retryable
        self.action_name = action_name
        self.action_kind = action_kind
        self.field_paths = field_paths
        self.error_types = error_types
        # Internal billable response; public diagnostics never serialize it.
        self.response = response
        self.prior_responses = prior_responses
        super().__init__(message)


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
