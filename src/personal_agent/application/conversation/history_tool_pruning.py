"""Tool results on the current history surface and their replacement contract."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from .history_models import HistoryNode, HistoryPrune


@dataclass(frozen=True, slots=True)
class VisibleToolResult:
    node: HistoryNode
    content: str


class ToolResultPruner(Protocol):
    def propose(
        self, results: Sequence[VisibleToolResult], *, revision: int,
    ) -> tuple[HistoryPrune, ...]: ...
