"""Pure materialization of the model-visible Conversation decision contract."""

from __future__ import annotations

from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS

def build_interaction_system_prompt(
    *,
    capability_projection: str,
    explicit_research_entry: bool = False,
    prompts: PromptCatalog = DEFAULT_PROMPTS,
) -> str:
    """Materialize the system instructions and run capabilities."""
    return prompts.get("conversation.action").render(
        research_entry=(prompts.get("conversation.research_entry.explicit").template
                        if explicit_research_entry else ""),
        projection=capability_projection,
    )


__all__ = ["build_interaction_system_prompt"]
