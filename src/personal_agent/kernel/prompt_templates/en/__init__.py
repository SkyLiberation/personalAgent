"""Complete, independently versioned English production prompt resources."""

from personal_agent.kernel.prompt_registry import PromptTranslation

from . import (
    artifacts,
    conversation,
    interaction_verification,
    bash_execution,
    retrieval_experiment,
    runtime,
    web_search,
    skills,
    mcp_loading,
    supplemental,
    reading_feedback,
    owned_feedback,
    result_feedback,
    service_feedback,
    context_feedback,
)
from .metadata import METADATA_TRANSLATIONS


TRANSLATIONS: dict[str, PromptTranslation] = {}
for _module in (artifacts, conversation, interaction_verification,
                runtime, retrieval_experiment, bash_execution, web_search, skills, mcp_loading,
                supplemental, reading_feedback, owned_feedback, result_feedback,
                service_feedback, context_feedback):
    if set(TRANSLATIONS) & set(_module.TRANSLATIONS):
        raise ValueError("Duplicate English prompt names")
    TRANSLATIONS.update(_module.TRANSLATIONS)

__all__ = ["TRANSLATIONS", "METADATA_TRANSLATIONS"]
