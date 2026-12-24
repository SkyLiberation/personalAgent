"""Complete, independently versioned English production prompt resources."""

from personal_agent.kernel.prompt_registry import PromptTranslation

from . import (
    artifacts,
    conversation,
    bash_execution,
    retrieval_experiment,
    runtime,
    web_search,
    skills,
    mcp_loading,
    ptc,
    supplemental,
    reading_feedback,
    owned_feedback,
    result_feedback,
    service_feedback,
    context_feedback,
    session_goal,
    todo,
    plan_mode,
)
from .metadata import METADATA_TRANSLATIONS


TRANSLATIONS: dict[str, PromptTranslation] = {}
for _module in (artifacts, conversation,
                runtime, retrieval_experiment, bash_execution, web_search, skills, mcp_loading, ptc,
                supplemental, reading_feedback, owned_feedback, result_feedback,
                service_feedback, context_feedback, session_goal, todo, plan_mode):
    if set(TRANSLATIONS) & set(_module.TRANSLATIONS):
        raise ValueError("Duplicate English prompt names")
    TRANSLATIONS.update(_module.TRANSLATIONS)

__all__ = ["TRANSLATIONS", "METADATA_TRANSLATIONS"]
