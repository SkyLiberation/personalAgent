"""Pressure-only projections of settled tool results."""

from collections.abc import Sequence

from personal_agent.kernel.prompt_registry import PromptCatalog

from .models import InteractionTrace


_THRESHOLD = 8_192
_HEAD = 4_096
_TAIL = 1_024
_RECENT_DECISIONS = 2


def pruning_candidates(sources: Sequence[InteractionTrace]) -> frozenset[tuple[str, int]]:
    steps = [
        (source.turn_id, step.step_no)
        for source in sources
        for step in source.responded_steps
        if step.step_no is not None and step.consumed
    ]
    return frozenset(steps[:-_RECENT_DECISIONS])


def prune_history_tool_result(content: str, *, prompts: PromptCatalog) -> str:
    if len(content) <= _THRESHOLD:
        return content
    omitted = prompts.render("conversation.context.tool.omitted", count=len(content) - _HEAD - _TAIL)
    return f"{content[:_HEAD]}\n\n[… {omitted} …]\n\n{content[-_TAIL:]}"
