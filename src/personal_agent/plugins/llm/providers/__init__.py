"""Deployment factories shared by plugin installation and standalone evaluation."""

from .deepseek import deepseek_adapter
from .mimo import mimo_adapter
from .minimax import minimax_adapter
from .openai_compatible import (
    openai_compatible_adapter,
)

PROVIDER_FACTORIES = {
    "llm-openai-compatible": openai_compatible_adapter,
    "llm-deepseek": deepseek_adapter,
    "llm-minimax": minimax_adapter,
    "llm-mimo": mimo_adapter,
}
