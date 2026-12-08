"""HTTP status for an already classified public Conversation failure."""

from personal_agent.application.conversation.errors import ConversationFailureDetail


def conversation_failure_status_code(failure: ConversationFailureDetail) -> int:
    if failure.reason_code == "turn_stopped":
        return 409
    if failure.reason_code == "provider_timeout":
        return 504
    if failure.reason_code in {"provider_quota_exhausted", "provider_rate_limited", "provider_temporarily_unavailable"}:
        return 503
    if failure.failure_stage in {
        "provider_request", "provider_structured_decode", "provider_action_decode", "application_action_decode",
    }:
        return 502
    return 500
