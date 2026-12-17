"""Pressure-only projections of settled tool results."""

from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel, Field

from personal_agent.kernel.prompt_registry import PromptCatalog

from .models import InteractionTrace


_THRESHOLD = 8_192
_HEAD = 4_096
_TAIL = 1_024


class PruningConfig(BaseModel, frozen=True, extra="forbid"):
    keep_recent: int = Field(default=2, strict=True, ge=1)


@dataclass(frozen=True, slots=True)
class ToolResultPruner:
    config: PruningConfig

    def candidates(self, sources: Sequence[InteractionTrace]) -> frozenset[tuple[str, int]]:
        steps = [
            (source.turn_id, step.step_no)
            for source in sources
            for step in source.responded_steps
            if step.step_no is not None and step.consumed
        ]
        return frozenset(steps[:-self.config.keep_recent])


def prune_history_tool_result(content: str, *, prompts: PromptCatalog) -> str:
    if len(content) <= _THRESHOLD:
        return content
    omitted = prompts.render("conversation.context.tool.omitted", count=len(content) - _HEAD - _TAIL)
    return f"{content[:_HEAD]}\n\n[… {omitted} …]\n\n{content[-_TAIL:]}"
