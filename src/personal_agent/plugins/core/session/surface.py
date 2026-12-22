"""Read-only, revision-bound model history. Request messages keep their source with their text."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

from personal_agent.application.conversation.history_models import (
    HistoryActivation, HistoryCompactionCheckpoint, HistoryNode, HistoryPrune, HistorySummaryLayout, HistoryTurnPosition,
)
from personal_agent.application.conversation.models import ConversationMessage
from personal_agent.kernel.contracts.scope import TurnId


@dataclass(frozen=True, slots=True)
class SurfaceMessage:
    role: Literal["system", "user", "assistant"]
    content: str
    source: HistoryNode | None = None


@dataclass(frozen=True, slots=True)
class ConversationSlot:
    """A position in the delivered transcript, anchored to its original turn."""

    message: ConversationMessage
    source: HistoryNode
    index: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class SurfacePreview:
    """One capacity measurement, never an instruction to persist an edit."""

    candidate: HistoryActivation | None = None
    prune_eligible: frozenset[tuple[str, int]] = frozenset()


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionSurface:
    """Effective history in order, with a separate index for tracing replaced sources."""

    position: tuple[HistoryTurnPosition, ...]
    context_origins: tuple[HistoryTurnPosition, ...]
    conversation: tuple[ConversationSlot, ...]
    nodes: tuple[HistoryNode, ...]
    by_id: Mapping[str, HistoryNode]
    replaced_by: Mapping[HistoryNode, HistoryNode]
    source_refs: Mapping[HistoryNode, tuple[HistoryNode, ...]]
    pruned: Mapping[HistoryNode, HistoryPrune]
    summary: HistorySummaryLayout | None
    activation_digest: str

    def derive_messages(
        self, *, system: str, attachments: Mapping[int, str],
    ) -> tuple[SurfaceMessage, ...]:
        """Bind the current prompt and scoped history to their exact delivered message slots."""
        entries = [SurfaceMessage("system", system)]
        for slot in self.conversation:
            content = slot.message.content
            if slot.index is not None and slot.index in attachments:
                content += "\n\n" + attachments[slot.index]
            entries.append(SurfaceMessage(slot.message.role, content, slot.source))
        return tuple(entries)

    @property
    def checkpoint(self) -> HistoryCompactionCheckpoint | None:
        return self.summary.checkpoint if self.summary is not None else None

    def hides(self, node: HistoryNode) -> bool:
        effective = self.effective(node)
        return effective != node and effective.kind == "summary"

    def active(self, node: HistoryNode) -> bool:
        if node not in self:
            return False
        if node.kind == "placeholder":
            return (self.summary is not None and node.turn_id == self.summary.node.turn_id
                    and node.created_revision == self.summary.node.created_revision)
        return node not in self.replaced_by

    def effective(self, node: HistoryNode) -> HistoryNode:
        while node in self.replaced_by:
            node = self.replaced_by[node]
        return node

    def __contains__(self, node: HistoryNode) -> bool:
        return self.by_id.get(node.id) == node


def history_digest_text(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def step_nodes(turn_id: TurnId, step_no: int, call_ids: Sequence[str]) -> tuple[HistoryNode, ...]:
    return (HistoryNode(turn_id=turn_id, kind="assistant", step_no=step_no),
            *(HistoryNode(turn_id=turn_id, kind="result", step_no=step_no, call_id=key) for key in call_ids))
