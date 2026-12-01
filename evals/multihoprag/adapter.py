"""Provide stable corpus evidence IDs for MultiHopRAG article URLs."""
from __future__ import annotations

import hashlib

from .loader import MHRQuery


def article_id(url: str) -> str:
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
    return f"mhr_{digest}"


def expected_article_ids(query: MHRQuery) -> set[str]:
    return {article_id(url) for url in query.evidence_urls}
