"""Map Open RAGBench documents and sections to evidence IDs."""
from __future__ import annotations

from evals.shared_evidence_selector import EvidenceUnit

from .loader import RAGBenchDoc, RAGBenchQuery


def corpus_evidence_units(docs: dict[str, RAGBenchDoc]) -> list[EvidenceUnit]:
    units: list[EvidenceUnit] = []
    for doc_id, doc in docs.items():
        parent_id = f"ragbench_{doc_id}"
        units.append(EvidenceUnit(
            id=parent_id,
            text=doc.abstract,
            title=doc.title,
            kind="document",
        ))
        units.extend(
            EvidenceUnit(
                id=f"{parent_id}_sec_{index}",
                text=section,
                title=section[:80],
                parent_id=parent_id,
                kind="section",
            )
            for index, section in enumerate(doc.sections)
        )
    return units


def expected_note_ids(query: RAGBenchQuery) -> tuple[str, str]:
    """Return the expected section and document evidence IDs."""
    parent_id = f"ragbench_{query.relevant_doc_id}"
    return f"{parent_id}_sec_{query.relevant_section_idx}", parent_id
