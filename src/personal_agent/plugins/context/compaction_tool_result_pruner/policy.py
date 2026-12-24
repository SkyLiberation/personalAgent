"""Prune the middle of visible tool results using the DSH character budgets."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Self

from pydantic import BaseModel, Field, model_validator

from personal_agent.application.conversation.history_models import HistoryPrune
from personal_agent.application.conversation.history_tool_pruning import VisibleToolResult
from personal_agent.plugins.core.session.surface import history_digest_text

PRUNE_MARKER = "\n\n[... tool result middle pruned ...]\n\n"


class PruningConfig(BaseModel, frozen=True, extra="forbid"):
    threshold_chars: int = Field(default=8192, alias="thresholdChars", strict=True, ge=1)
    head_chars: int = Field(default=4096, alias="headChars", strict=True, ge=0)
    tail_chars: int = Field(default=1024, alias="tailChars", strict=True, ge=0)

    @model_validator(mode="after")
    def validate_budget(self) -> Self:
        if self.head_chars + len(PRUNE_MARKER) + self.tail_chars > self.threshold_chars:
            raise ValueError("headChars、裁剪标记和 tailChars 的总长度不能超过 thresholdChars")
        return self


@dataclass(frozen=True, slots=True)
class HeadTailPruner:
    config: PruningConfig

    def prune_content(self, text: str) -> str | None:
        if len(text) <= self.config.threshold_chars:
            return None
        tail_start = len(text) - self.config.tail_chars
        return text[:self.config.head_chars] + PRUNE_MARKER + text[tail_start:]

    def propose(
        self, results: Sequence[VisibleToolResult], *, revision: int,
    ) -> tuple[HistoryPrune, ...]:
        edits = []
        for result in results:
            shortened = self.prune_content(result.content)
            if shortened is None:
                continue
            edits.append(HistoryPrune(
                target=result.node,
                replacement=result.node.model_copy(update={"created_revision": revision}),
                source_digest=history_digest_text(result.content),
                shortened_digest=history_digest_text(shortened),
                shortened_text=shortened,
            ))
        return tuple(edits)
