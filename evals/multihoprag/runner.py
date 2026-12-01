"""Run the MultiHopRAG article-level keyword baseline."""
from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass
from pathlib import Path

from .adapter import article_id, expected_article_ids
from .loader import CorpusMode, MHRDoc, MHRQuery, load_benchmark
from .metrics import RetrievalReport, compute_grouped_report, format_grouped_report


@dataclass(frozen=True)
class BenchmarkRunResult:
    strategy: str
    description: str
    grouped: dict[str, RetrievalReport]
    elapsed_seconds: float
    num_docs: int
    num_queries: int
    corpus_mode: str

    def as_dict(self) -> dict:
        payload = {
            "strategy": self.strategy,
            "strategy_version": "keyword_parent_only_v1",
            "description": self.description,
            "elapsed_seconds": self.elapsed_seconds,
            "num_docs": self.num_docs,
            "num_queries": self.num_queries,
            "corpus_mode": self.corpus_mode,
            "metrics": self.grouped["overall"].as_dict(),
            "grouped_metrics": {
                qtype: report.as_dict() for qtype, report in self.grouped.items()
            },
        }
        return payload


def _rank_articles(
    queries: list[MHRQuery], docs: dict[str, MHRDoc], *, limit: int
) -> list[tuple[str, list[str]]]:
    haystacks = {
        article_id(url): f"{doc.title} {doc.body[:200]} {doc.body}".lower()
        for url, doc in docs.items()
    }
    rankings: list[tuple[str, list[str]]] = []
    for query in queries:
        tokens = {token.lower() for token in query.query_text.split()}
        scored: list[tuple[int, str]] = []
        for evidence_id, haystack in haystacks.items():
            score = sum(1 for token in tokens if token in haystack)
            if score > 0:
                scored.append((score, evidence_id))
        scored.sort(key=lambda item: item[0], reverse=True)
        rankings.append((query.query_id, [evidence_id for _, evidence_id in scored[:limit]]))
    return rankings


def run_multihoprag(
    *,
    strategy_names: list[str],
    num_queries: int | None = None,
    seed: int = 42,
    corpus_mode: CorpusMode = "relevant",
    limit: int = 10,
) -> list[BenchmarkRunResult]:
    strategies = [name.strip().lower() for name in strategy_names]
    for strategy in strategies:
        if strategy != "keyword":
            raise ValueError(f"Unknown MultiHopRAG strategy '{strategy}'. Available: keyword")

    queries, docs = load_benchmark(num_queries=num_queries, seed=seed, corpus_mode=corpus_mode)
    relevance = {query.query_id: expected_article_ids(query) for query in queries}
    query_types = {query.query_id: query.question_type for query in queries}
    results: list[BenchmarkRunResult] = []
    for strategy in strategies:
        started_at = time.perf_counter()
        rankings = _rank_articles(queries, docs, limit=limit)
        elapsed_seconds = time.perf_counter() - started_at
        results.append(BenchmarkRunResult(
            strategy=strategy,
            description="Keyword overlap over complete articles.",
            grouped=compute_grouped_report(rankings, relevance, query_types),
            elapsed_seconds=elapsed_seconds,
            num_docs=len(docs),
            num_queries=len(queries),
            corpus_mode=corpus_mode,
        ))
    return results


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--strategies",
        default="keyword",
        choices=("keyword",),
        help="Retrieval strategy.",
    )
    parser.add_argument("--num-queries", type=int, default=None)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--corpus-mode", choices=("relevant", "full"), default="relevant")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON output path.")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    results = run_multihoprag(
        strategy_names=[args.strategies],
        num_queries=args.num_queries,
        seed=args.seed,
        corpus_mode=args.corpus_mode,
        limit=args.limit,
    )

    payload = [result.as_dict() for result in results]
    for result in results:
        print(f"\n[{result.strategy}] {result.elapsed_seconds:.2f}s")
        print(format_grouped_report(result.grouped))

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"\nWrote {args.output}")


if __name__ == "__main__":
    main()
