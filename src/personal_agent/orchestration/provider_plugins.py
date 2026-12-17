"""Deployment factories shared by plugin installation and standalone evaluation."""

from personal_agent.infra.model_providers.deepseek import deepseek_adapter
from personal_agent.infra.model_providers.mimo import mimo_adapter
from personal_agent.infra.model_providers.minimax import minimax_adapter
from personal_agent.infra.model_providers.openai_compatible import (
    openai_compatible_adapter,
)

PROVIDER_FACTORIES = {
    "llm-openai-compatible": openai_compatible_adapter,
    "llm-deepseek": deepseek_adapter,
    "llm-minimax": minimax_adapter,
    "llm-mimo": mimo_adapter,
}
