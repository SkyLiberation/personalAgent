"""Run Open RAGBench lexical retrieval evaluations."""
from __future__ import annotations

import argparse
import json
import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from evals.shared_evidence_selector import prepare_shared_evidence_corpus, select_shared_evidence

from .adapter import corpus_evidence_units, expected_note_ids
from .loader import CorpusMode, RAGBenchDoc, RAGBenchQuery, load_benchmark
from .metrics import RetrievalReport, compute_report


class BenchmarkStrategy(Protocol):
    name: str
    description: str

    def evaluate(
        self,
        queries: list[RAGBenchQuery],
        docs: dict[str, RAGBenchDoc],
        *,
        limit: int,
        context: "BenchmarkContext",
    ) -> tuple[list[tuple[str, list[str]]], dict[str, set[str]]]:
        ...


@dataclass(frozen=True)
class BenchmarkContext:
    eval_snapshots: dict[str, list[dict]] | None = None
    strategy_configs: dict[str, dict[str, object]] = field(default_factory=dict)


@dataclass(frozen=True)
class BenchmarkRunResult:
    strategy: str
    description: str
    report: RetrievalReport
    elapsed_seconds: float
    num_docs: int
    num_queries: int
    corpus_mode: str
    diagnostics: list[dict] | None = None
    diagnostic_summary: dict | None = None
    strategy_version: str = ""
    strategy_config: dict[str, object] | None = None

    def as_dict(self) -> dict:
        payload = {
            "strategy": self.strategy,
            "strategy_version": self.strategy_version,
            "description": self.description,
            "elapsed_seconds": self.elapsed_seconds,
            "num_docs": self.num_docs,
            "num_queries": self.num_queries,
            "corpus_mode": self.corpus_mode,
            "metrics": self.report.as_dict(),
        }
        if self.strategy_config is not None:
            payload["strategy_config"] = self.strategy_config
        if self.diagnostic_summary is not None:
            payload["diagnostic_summary"] = self.diagnostic_summary
        if self.diagnostics is not None:
            payload["diagnostics"] = self.diagnostics
        return payload


@dataclass(frozen=True)
class KeywordSearchStrategy:
    name: str = "keyword"
    description: str = "Deterministic offline keyword-overlap baseline."

    def evaluate(
        self,
        queries: list[RAGBenchQuery],
        docs: dict[str, RAGBenchDoc],
        *,
        limit: int,
        context: BenchmarkContext,
    ) -> tuple[list[tuple[str, list[str]]], dict[str, set[str]]]:
        units = corpus_evidence_units(docs)
        parent_ids = {unit.id: unit.parent_id for unit in units}
        haystacks = {
            unit.id: f"{unit.title} {unit.text[:200]} {unit.text}".lower()
            for unit in units
        }

        rankings: list[tuple[str, list[str]]] = []
        relevance: dict[str, set[str]] = {}
        for query in queries:
            tokens = {token.lower() for token in query.query_text.split() if token.strip()}
            scored: list[tuple[int, str]] = []
            for note_id, haystack in haystacks.items():
                score = sum(1 for token in tokens if token in haystack)
                if score > 0:
                    scored.append((score, note_id))
            scored.sort(key=lambda item: item[0], reverse=True)

            seen_parents: set[str] = set()
            result_ids: list[str] = []
            for _, note_id in scored:
                if len(result_ids) >= limit * 2:
                    break
                pid = parent_ids[note_id]
                if pid is not None:
                    if pid in seen_parents:
                        continue
                    seen_parents.add(pid)
                    result_ids.append(note_id)
                    if pid not in result_ids:
                        result_ids.append(pid)
                else:
                    result_ids.append(note_id)

            rankings.append((query.query_id, result_ids[:limit]))
            section_id, parent_id = expected_note_ids(query)
            relevance[query.query_id] = {section_id, parent_id}
        return rankings, relevance


@dataclass(frozen=True)
class StructuralRetrieverStrategy:
    name: str = "structural"
    description: str = (
        "Offline structural retriever baseline over the dataset's document and section hierarchy with "
        "local section scoring and parent/sibling score propagation."
    )

    def evaluate(
        self,
        queries: list[RAGBenchQuery],
        docs: dict[str, RAGBenchDoc],
        *,
        limit: int,
        context: BenchmarkContext,
    ) -> tuple[list[tuple[str, list[str]]], dict[str, set[str]]]:
        graph = _build_structural_index(docs)

        rankings: list[tuple[str, list[str]]] = []
        relevance: dict[str, set[str]] = {}
        for query in queries:
            rankings.append((query.query_id, _rank_structural_notes(query.query_text, graph, limit=limit)))
            section_id, parent_id = expected_note_ids(query)
            relevance[query.query_id] = {section_id, parent_id}
        return rankings, relevance


@dataclass(frozen=True)
class DocFirstSectionRerankStrategy:
    name: str = "doc_first_section"
    description: str = (
        "Offline two-stage baseline: rank documents first, then rerank sections "
        "within top documents."
    )
    top_docs: int = 5

    def evaluate(
        self,
        queries: list[RAGBenchQuery],
        docs: dict[str, RAGBenchDoc],
        *,
        limit: int,
        context: BenchmarkContext,
    ) -> tuple[list[tuple[str, list[str]]], dict[str, set[str]]]:
        graph = _build_structural_index(docs)

        rankings: list[tuple[str, list[str]]] = []
        relevance: dict[str, set[str]] = {}
        for query in queries:
            ranked = _rank_doc_first_sections(
                query.query_text,
                graph,
                limit=limit,
                top_docs=self.top_docs,
            )
            rankings.append((query.query_id, ranked))
            section_id, parent_id = expected_note_ids(query)
            relevance[query.query_id] = {section_id, parent_id}
            _record_eval_snapshot(
                context,
                self.name,
                {
                    "query_id": query.query_id,
                    "query_text": query.query_text,
                    "expected_note_ids": [section_id, parent_id],
                    "ranked_ids": ranked,
                    **_diagnose_retrieval(
                        section_id=section_id,
                        parent_id=parent_id,
                        ranked_ids=ranked,
                    ),
                },
            )
        return rankings, relevance


@dataclass(frozen=True)
class SharedEvidenceSelectorStrategy:
    name: str = "ask_retrieve_shared_evidence_selector_lexical"
    description: str = "Lexical and support scoring over corpus evidence."

    def evaluate(
        self,
        queries: list[RAGBenchQuery],
        docs: dict[str, RAGBenchDoc],
        *,
        limit: int,
        context: BenchmarkContext,
    ) -> tuple[list[tuple[str, list[str]]], dict[str, set[str]]]:
        corpus = prepare_shared_evidence_corpus(corpus_evidence_units(docs))
        rankings: list[tuple[str, list[str]]] = []
        relevance: dict[str, set[str]] = {}
        for query in queries:
            selection = select_shared_evidence(query.query_text, corpus, limit=limit)
            ranked = selection.ranked_ids
            section_id, parent_id = expected_note_ids(query)
            rankings.append((query.query_id, ranked))
            relevance[query.query_id] = {section_id, parent_id}
            _record_eval_snapshot(
                context,
                self.name,
                {
                    "query_id": query.query_id,
                    "query_text": query.query_text,
                    "expected_note_ids": [section_id, parent_id],
                    "ranked_ids": ranked,
                    **selection.diagnostics,
                    **_diagnose_retrieval(section_id=section_id, parent_id=parent_id, ranked_ids=ranked),
                },
            )
        return rankings, relevance


@dataclass(frozen=True)
class _StructuralSection:
    note_id: str
    index: int
    tokens: set[str]


@dataclass(frozen=True)
class _StructuralDoc:
    note_id: str
    tokens: set[str]
    sections: list[_StructuralSection]


@dataclass(frozen=True)
class _StructuralIndex:
    docs: list[_StructuralDoc]
    sections: list[_StructuralSection]
    document_frequency: dict[str, int]
    num_sections: int


def _record_eval_snapshot(context: BenchmarkContext, strategy_name: str, snapshot: dict) -> None:
    if context.eval_snapshots is None:
        return
    strategy_config = context.strategy_configs.get(strategy_name)
    if strategy_config:
        snapshot = {
            "strategy_version": strategy_config.get("strategy_version", ""),
            "strategy_config": dict(strategy_config),
            **snapshot,
        }
    context.eval_snapshots.setdefault(strategy_name, []).append(snapshot)


def _first_rank(ranked_ids: list[str], expected_ids: set[str]) -> int | None:
    for index, note_id in enumerate(ranked_ids, 1):
        if note_id in expected_ids:
            return index
    return None


def _parent_id(note_id: str) -> str:
    return re.sub(r"_sec_\d+$", "", note_id)


def _doc_rank(ranked_ids: list[str], parent_id: str) -> int | None:
    for index, note_id in enumerate(ranked_ids, 1):
        if _parent_id(note_id) == parent_id:
            return index
    return None


def _diagnose_retrieval(
    *, section_id: str, parent_id: str, ranked_ids: list[str]
) -> dict[str, object]:
    final_rank = _first_rank(ranked_ids, {section_id, parent_id})
    final_doc_rank = _doc_rank(ranked_ids, parent_id)
    if final_rank is not None:
        miss_type = "hit"
    elif final_doc_rank is None:
        miss_type = "doc_miss"
    else:
        miss_type = "section_miss"
    return {
        "miss_type": miss_type,
        "final_rank": final_rank,
        "final_doc_rank": final_doc_rank,
    }


def _summarize_diagnostics(diagnostics: list[dict] | None) -> dict | None:
    if not diagnostics:
        return None

    def ids_for(diag: dict, key: str) -> list[str]:
        value = diag.get(key)
        return [str(item) for item in value] if isinstance(value, list) else []

    def doc_hit(ids: list[str], parent_id: str, cutoff: int) -> bool:
        return any(_parent_id(note_id) == parent_id for note_id in ids[:cutoff])

    def section_hit(ids: list[str], section_id: str, cutoff: int) -> bool:
        return section_id in ids[:cutoff]

    summary: dict[str, object] = {"num_queries": len(diagnostics)}
    miss_counts: dict[str, int] = {}
    for diag in diagnostics:
        miss_type = str(diag.get("miss_type") or "unknown")
        miss_counts[miss_type] = miss_counts.get(miss_type, 0) + 1
    summary["miss_type_counts"] = miss_counts

    stages = {"final": "ranked_ids"}
    cutoffs = (1, 3, 5, 10, 20)

    for stage, key in stages.items():
        observed = 0
        first_relevant_ranks: list[int] = []
        doc_ranks: list[int] = []
        section_hits = {cutoff: 0 for cutoff in cutoffs}
        doc_hits = {cutoff: 0 for cutoff in cutoffs}
        any_hits = {cutoff: 0 for cutoff in cutoffs}

        for diag in diagnostics:
            expected_ids = [str(item) for item in diag.get("expected_note_ids", [])]
            if len(expected_ids) < 2:
                continue
            section_id, parent_id = expected_ids[0], expected_ids[1]
            ids = ids_for(diag, key)
            if not ids:
                continue
            observed += 1
            expected = {section_id, parent_id}

            first_rank = _first_rank(ids, expected)
            if first_rank is not None:
                first_relevant_ranks.append(first_rank)
            doc_rank = _doc_rank(ids, parent_id)
            if doc_rank is not None:
                doc_ranks.append(doc_rank)

            for cutoff in cutoffs:
                top_ids = ids[:cutoff]
                if section_hit(top_ids, section_id, cutoff):
                    section_hits[cutoff] += 1
                if doc_hit(top_ids, parent_id, cutoff):
                    doc_hits[cutoff] += 1
                if expected & set(top_ids):
                    any_hits[cutoff] += 1

        if observed == 0:
            continue

        stage_summary: dict[str, object] = {
            "observed_queries": observed,
            "mean_first_relevant_rank": (
                round(sum(first_relevant_ranks) / len(first_relevant_ranks), 4)
                if first_relevant_ranks else None
            ),
            "mean_doc_rank": (
                round(sum(doc_ranks) / len(doc_ranks), 4)
                if doc_ranks else None
            ),
        }
        for cutoff in cutoffs:
            stage_summary[f"section_recall_{cutoff}"] = round(section_hits[cutoff] / observed, 4)
            stage_summary[f"doc_recall_{cutoff}"] = round(doc_hits[cutoff] / observed, 4)
            stage_summary[f"any_recall_{cutoff}"] = round(any_hits[cutoff] / observed, 4)
        summary[stage] = stage_summary

    return summary


def _build_structural_index(docs: dict[str, RAGBenchDoc]) -> _StructuralIndex:
    graph_docs: list[_StructuralDoc] = []
    sections: list[_StructuralSection] = []
    document_frequency: dict[str, int] = {}

    for doc_id, doc in docs.items():
        parent_id = f"ragbench_{doc_id}"
        doc_tokens = set(_structural_tokens(f"{doc.title}\n{doc.abstract}"))
        doc_sections: list[_StructuralSection] = []
        for index, section_text in enumerate(doc.sections):
            section = _StructuralSection(
                note_id=f"{parent_id}_sec_{index}",
                index=index,
                tokens=set(_structural_tokens(section_text)),
            )
            doc_sections.append(section)
            sections.append(section)
            for token in section.tokens:
                document_frequency[token] = document_frequency.get(token, 0) + 1
        graph_docs.append(
            _StructuralDoc(
                note_id=parent_id,
                tokens=doc_tokens,
                sections=doc_sections,
            )
        )

    return _StructuralIndex(
        docs=graph_docs,
        sections=sections,
        document_frequency=document_frequency,
        num_sections=max(1, len(sections)),
    )


def _rank_structural_notes(query: str, graph: _StructuralIndex, *, limit: int) -> list[str]:
    query_tokens = _structural_tokens(query)
    if not query_tokens:
        return []

    section_scores: dict[str, float] = {}
    parent_scores: dict[str, float] = {}
    sections_by_id = {section.note_id: section for section in graph.sections}

    for doc in graph.docs:
        doc_score = _token_score(query_tokens, doc.tokens, graph)
        if doc_score > 0:
            parent_scores[doc.note_id] = doc_score * 0.8

        best_section_score = 0.0
        for section in doc.sections:
            local_score = _token_score(query_tokens, section.tokens, graph)
            propagated_score = local_score + doc_score * 0.25
            if propagated_score <= 0:
                continue
            section_scores[section.note_id] = propagated_score
            best_section_score = max(best_section_score, local_score)

        if best_section_score > 0:
            parent_scores[doc.note_id] = max(parent_scores.get(doc.note_id, 0.0), best_section_score * 0.7)
            for section in doc.sections:
                if section.note_id in section_scores:
                    section_scores[section.note_id] += best_section_score * 0.1

    scored_items: list[tuple[float, str]] = []
    scored_items.extend((score, note_id) for note_id, score in section_scores.items())
    scored_items.extend((score, note_id) for note_id, score in parent_scores.items())
    scored_items.sort(key=lambda item: (item[0], _structural_tiebreak(item[1], sections_by_id)), reverse=True)

    ranked: list[str] = []
    seen: set[str] = set()
    for _, note_id in scored_items:
        if note_id in seen:
            continue
        ranked.append(note_id)
        seen.add(note_id)
        if len(ranked) >= limit:
            break
    return ranked


def _rank_doc_first_sections(
    query: str,
    graph: _StructuralIndex,
    *,
    limit: int,
    top_docs: int,
) -> list[str]:
    query_tokens = _structural_tokens(query)
    if not query_tokens:
        return []

    doc_scores: list[tuple[float, _StructuralDoc]] = []
    section_local_scores: dict[str, float] = {}
    for doc in graph.docs:
        doc_score = _token_score(query_tokens, doc.tokens, graph)
        best_section_score = 0.0
        for section in doc.sections:
            section_score = _token_score(query_tokens, section.tokens, graph)
            section_local_scores[section.note_id] = section_score
            best_section_score = max(best_section_score, section_score)
        combined = doc_score * 0.55 + best_section_score * 0.85
        if combined > 0:
            doc_scores.append((combined, doc))
    doc_scores.sort(key=lambda item: (item[0], item[1].note_id), reverse=True)

    ranked: list[str] = []
    seen: set[str] = set()
    for doc_score, doc in doc_scores[:max(1, top_docs)]:
        section_scores: list[tuple[float, str]] = []
        for section in doc.sections:
            section_score = section_local_scores.get(section.note_id, 0.0)
            propagated = section_score + doc_score * 0.2
            if propagated <= 0:
                continue
            section_scores.append((propagated, section.note_id))
        section_scores.sort(key=lambda item: (item[0], item[1]), reverse=True)
        for _, note_id in section_scores:
            if note_id not in seen:
                ranked.append(note_id)
                seen.add(note_id)
                if len(ranked) >= limit:
                    return ranked
        if doc.note_id not in seen:
            ranked.append(doc.note_id)
            seen.add(doc.note_id)
            if len(ranked) >= limit:
                return ranked
    return ranked


def _token_score(query_tokens: list[str], candidate_tokens: set[str], graph: _StructuralIndex) -> float:
    score = 0.0
    for token in query_tokens:
        if token not in candidate_tokens:
            continue
        document_frequency = graph.document_frequency.get(token, 0)
        inverse_document_frequency = math.log((graph.num_sections + 1) / (document_frequency + 1)) + 1.0
        score += inverse_document_frequency * (1.5 if len(token) >= 6 else 1.0)
    return score


def _structural_tiebreak(note_id: str, sections_by_id: dict[str, _StructuralSection]) -> float:
    section = sections_by_id.get(note_id)
    if section is None:
        return 0.0
    return -float(section.index)


def _structural_tokens(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in re.findall(r"[A-Za-z0-9_+-]+|[\u4e00-\u9fff]+", text.lower()):
        if len(raw) < 2 or raw in _STRUCTURAL_STOPWORDS:
            continue
        tokens.append(raw)
    return tokens


_STRUCTURAL_STOPWORDS = {
    "the",
    "and",
    "for",
    "from",
    "with",
    "that",
    "this",
    "are",
    "was",
    "were",
    "into",
    "about",
    "what",
    "which",
    "where",
    "when",
    "how",
    "why",
    "who",
}


_STRATEGIES: dict[str, BenchmarkStrategy] = {
    strategy.name: strategy
    for strategy in (
        KeywordSearchStrategy(),
        StructuralRetrieverStrategy(),
        DocFirstSectionRerankStrategy(),
        SharedEvidenceSelectorStrategy(),
    )
}


def list_strategy_names() -> list[str]:
    return list(_STRATEGIES)


def get_strategy(name: str) -> BenchmarkStrategy:
    strategy = _STRATEGIES.get(name.strip().lower())
    if strategy is None:
        available = ", ".join(list_strategy_names())
        raise ValueError(f"Unknown Open RAGBench strategy '{name}'. Available: {available}")
    return strategy


def run_open_ragbench(
    *,
    strategy_names: list[str],
    num_queries: int | None = None,
    seed: int = 42,
    corpus_mode: CorpusMode = "relevant",
    limit: int = 10,
) -> list[BenchmarkRunResult]:
    strategies = [get_strategy(name) for name in strategy_names]
    queries, docs = load_benchmark(
        num_queries=num_queries,
        seed=seed,
        corpus_mode=corpus_mode,
    )
    eval_snapshots: dict[str, list[dict]] = {}
    context = BenchmarkContext(eval_snapshots=eval_snapshots)
    results: list[BenchmarkRunResult] = []
    for strategy in strategies:
        strategy_config = {
            "strategy_name": strategy.name,
            "strategy_version": f"{strategy.name}_v1",
            "retrieval_backend": "lexical",
        }
        context.strategy_configs[strategy.name] = strategy_config
        started_at = time.perf_counter()
        rankings, relevance = strategy.evaluate(queries, docs, limit=limit, context=context)
        elapsed = time.perf_counter() - started_at
        report = compute_report(rankings, relevance)
        diagnostics = eval_snapshots.get(strategy.name)
        results.append(
            BenchmarkRunResult(
                strategy=strategy.name,
                description=strategy.description,
                report=report,
                elapsed_seconds=elapsed,
                num_docs=len(docs),
                num_queries=len(queries),
                corpus_mode=corpus_mode,
                diagnostics=diagnostics,
                diagnostic_summary=_summarize_diagnostics(diagnostics),
                strategy_version=str(strategy_config.get("strategy_version", "")),
                strategy_config=strategy_config,
            )
        )
    return results


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--strategies",
        default="keyword,structural",
        help=f"Comma-separated strategies. Available: {', '.join(list_strategy_names())}",
    )
    parser.add_argument("--num-queries", type=int, default=None)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--corpus-mode", choices=("relevant", "full"), default="relevant")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON output path.")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    strategy_names = [name.strip() for name in args.strategies.split(",") if name.strip()]
    results = run_open_ragbench(
        strategy_names=strategy_names,
        num_queries=args.num_queries,
        seed=args.seed,
        corpus_mode=args.corpus_mode,
        limit=args.limit,
    )

    payload = [result.as_dict() for result in results]
    for result in results:
        print(f"\n[{result.strategy}] {result.elapsed_seconds:.2f}s")
        print(result.report.summary())

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"\nWrote {args.output}")


if __name__ == "__main__":
    main()
