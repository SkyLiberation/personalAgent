"""MiniMax model-specific thinking and sampling support."""

from personal_agent.capabilities.contracts.model_failure import ProviderFailureReason
from personal_agent.infra.model_providers import ModelAdapter
from personal_agent.infra.model_providers.failure import ProviderError
from personal_agent.kernel.model_provider import (
    ChatModelCapabilities,
    ModelProviderConfigurationError,
)

from .openai_compatible import ChatParameters, OpenAICompatiblePolicy


def minimax_failure(error: ProviderError) -> ProviderFailureReason | None:
    # MiniMax's Token Plan endpoint embeds 2056 in a rate-limit envelope.
    if error.status == 429 and error.error_type == "rate_limit_error":
        message = error.message.strip().casefold()
        if (message.endswith("(2056)") and "token plan" in message
                and any(fragment in message for fragment in ("用量上限", "usage limit", "quota"))):
            return "quota_exhausted"
    return None


class MiniMaxPolicy(OpenAICompatiblePolicy):
    def published_reasoning_efforts(self, model: str) -> tuple[str, ...]:
        return ("low", "medium", "high", "xhigh", "max") if model.lower().startswith("minimax-m3.1") else ()

    def configure(self, request: ChatParameters) -> ChatModelCapabilities:
        thinking = request.thinking_mode()
        if thinking == "enabled":
            raise ModelProviderConfigurationError("MiniMax thinking.type must be adaptive or disabled")
        efforts = self.published_reasoning_efforts(request.model)
        if thinking == "disabled" and (efforts or not request.model.lower().startswith("minimax-m3")):
            raise ModelProviderConfigurationError(f"{request.model} does not support disabling thinking")
        effort = request.reasoning_effort
        if effort is not None and effort not in efforts:
            raise ModelProviderConfigurationError(f"{request.model} does not support reasoning_effort={effort!r}")
        return ChatModelCapabilities("max_completion_tokens", ("temperature", "top_p"))


def minimax_adapter() -> ModelAdapter:
    return ModelAdapter("minimax", MiniMaxPolicy, minimax_failure)
