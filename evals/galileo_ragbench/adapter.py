"""Map Galileo RAGBench rows to sentence evidence units and labels."""
from __future__ import annotations

import re

from evals.shared_evidence_selector import EvidenceUnit

from .loader import GalileoExample, RelevanceMode


def sentence_evidence_units(example: GalileoExample) -> list[EvidenceUnit]:
    units: dict[str, EvidenceUnit] = {}
    for sentence in example.sentences:
        sentence_id = sentence_note_id(example.query_id, sentence.key)
        title = f"{example.dataset_name} sentence {sentence.key}"
        units.setdefault(sentence_id, EvidenceUnit(
            id=sentence_id,
            text=sentence.text or title,
            title=title,
            parent_id=document_note_id(example.query_id, sentence.document_index),
            kind="sentence",
        ))
    return list(units.values())


def relevance_by_query(
    examples: list[GalileoExample],
    *,
    mode: RelevanceMode = "relevant",
) -> dict[str, set[str]]:
    relevance: dict[str, set[str]] = {}
    for example in examples:
        keys = (
            example.utilized_sentence_keys
            if mode == "utilized"
            else example.relevant_sentence_keys
        )
        relevance[example.query_id] = {
            sentence_note_id(example.query_id, key)
            for key in keys
        }
    return relevance


def document_note_id(query_id: str, document_index: int) -> str:
    return f"galileo_{_safe_id(query_id)}_doc_{document_index}"


def sentence_note_id(query_id: str, sentence_key: str) -> str:
    return f"galileo_{_safe_id(query_id)}_sent_{_safe_id(sentence_key)}"


def _safe_id(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", value.strip())
    return cleaned.strip("_") or "empty"
