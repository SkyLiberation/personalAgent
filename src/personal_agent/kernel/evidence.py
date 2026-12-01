"""Source evidence attached to web search observations."""
from __future__ import annotations

from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field


class EvidenceItem(BaseModel):
    evidence_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    source_type: Literal["web", "tool"]
    source_id: str = ""
    title: str = ""
    snippet: str = ""
    source_span: str | None = None
    source_ref: str | None = None
    source_fingerprint: str | None = None
    page_number: int | None = None
    url: str | None = None
    score: float = 0.0
    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def lineage(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "source_type": self.source_type,
            "source_id": self.source_id,
            "source_ref": self.source_ref,
            "source_fingerprint": self.source_fingerprint,
            "source_span": self.source_span,
            "page_number": self.page_number,
            "url": self.url,
        }
