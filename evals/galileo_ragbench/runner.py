"""Run Galileo RAGBench lexical sentence retrieval ablations."""
from __future__ import annotations

import argparse
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from evals.open_ragbench.metrics import RetrievalReport, compute_report
from evals.shared_evidence_selector import select_shared_evidence

from .adapter import relevance_by_query, sentence_evidence_units, sentence_note_id
from .loader import GalileoExample, Split, load_examples


class GalileoStrategy(Protocol):
    name: str
    description: str

    def evaluate(
        self,
        examples: list[GalileoExample],
        *,
        limit: int,
        context: "GalileoContext",
    ) -> list[tuple[str, list[str]]]:
        ...


@dataclass(frozen=True)
class GalileoContext:
    eval_snapshots: dict[str, list[dict]]


@dataclass(frozen=True)
class GalileoRunResult:
    strategy: str
    description: str
    relevant_report: RetrievalReport
    utilized_report: RetrievalReport
    elapsed_seconds: float
    subset: str
    split: str
    num_queries: int
    strategy_config: dict[str, object]
    diagnostics: list[dict] | None = None

    def as_dict(self) -> dict:
        payload = {
            "strategy": self.strategy,
            "description": self.description,
            "elapsed_seconds": self.elapsed_seconds,
            "subset": self.subset,
            "split": self.split,
            "num_queries": self.num_queries,
            "strategy_config": self.strategy_config,
            "metrics": self.relevant_report.as_dict(),
            "utilized_metrics": self.utilized_report.as_dict(),
        }
        if self.diagnostics is not None:
            payload["diagnostics"] = self.diagnostics
        return payload


@dataclass(frozen=True)
class KeywordSentenceStrategy:
    name: str = "galileo_keyword_sentence"
    description: str = "Keyword overlap baseline over sentence evidence."

    def evaluate(
        self,
        examples: list[GalileoExample],
        *,
        limit: int,
        context: GalileoContext,
    ) -> list[tuple[str, list[str]]]:
        rankings: list[tuple[str, list[str]]] = []
        for example in examples:
            ranked = _rank_keyword_sentences(example)[:limit]
            rankings.append((example.query_id, ranked))
            _record_snapshot(context, self.name, example, ranked)
        return rankings


@dataclass(frozen=True)
class DocFirstLexicalSentenceStrategy:
    name: str = "galileo_doc_first_lexical"
    description: str = "Document-first lexical sentence ranking."

    def evaluate(
        self,
        examples: list[GalileoExample],
        *,
        limit: int,
        context: GalileoContext,
    ) -> list[tuple[str, list[str]]]:
        rankings: list[tuple[str, list[str]]] = []
        for example in examples:
            ranked = _rank_doc_first_sentences_from_example(example)[:limit]
            rankings.append((example.query_id, ranked))
            _record_snapshot(context, self.name, example, ranked)
        return rankings


@dataclass(frozen=True)
class SharedEvidenceSelectorSentenceStrategy:
    name: str = "galileo_shared_evidence_selector"
    description: str = "Lexical and support scoring over sentence evidence."

    def evaluate(
        self,
        examples: list[GalileoExample],
        *,
        limit: int,
        context: GalileoContext,
    ) -> list[tuple[str, list[str]]]:
        rankings: list[tuple[str, list[str]]] = []
        for example in examples:
            selection = select_shared_evidence(
                example.question, sentence_evidence_units(example), limit=limit,
            )
            ranked = selection.ranked_ids
            rankings.append((example.query_id, ranked))
            _record_snapshot(context, self.name, example, ranked, extra=selection.diagnostics)
        return rankings


_STRATEGIES: dict[str, GalileoStrategy] = {
    strategy.name: strategy
    for strategy in (
        KeywordSentenceStrategy(),
        DocFirstLexicalSentenceStrategy(),
        SharedEvidenceSelectorSentenceStrategy(),
    )
}


def list_strategy_names() -> list[str]:
    return list(_STRATEGIES)


def get_strategy(name: str) -> GalileoStrategy:
    strategy = _STRATEGIES.get(name.strip().lower())
    if strategy is None:
        available = ", ".join(list_strategy_names())
        raise ValueError(f"Unknown Galileo RAGBench strategy '{name}'. Available: {available}")
    return strategy


def run_galileo_ragbench(
    *,
    strategy_names: list[str],
    subset: str = "covidqa",
    split: Split = "test",
    num_queries: int | None = None,
    seed: int = 13,
    limit: int = 10,
    cache_dir: Path | None = None,
) -> list[GalileoRunResult]:
    strategies = [get_strategy(name) for name in strategy_names]
    examples = load_examples(
        subset=subset,
        split=split,
        num_queries=num_queries,
        seed=seed,
        cache_dir=cache_dir,
    )
    relevant = relevance_by_query(examples, mode="relevant")
    utilized = relevance_by_query(examples, mode="utilized")

    eval_snapshots: dict[str, list[dict]] = {}
    context = GalileoContext(eval_snapshots=eval_snapshots)
    results: list[GalileoRunResult] = []
    for strategy in strategies:
        start = time.perf_counter()
        rankings = strategy.evaluate(examples, limit=limit, context=context)
        elapsed = round(time.perf_counter() - start, 3)
        config = _strategy_config(strategy)
        results.append(GalileoRunResult(
            strategy=strategy.name,
            description=strategy.description,
            relevant_report=compute_report(rankings, relevant),
            utilized_report=compute_report(rankings, utilized),
            elapsed_seconds=elapsed,
            subset=subset,
            split=split,
            num_queries=len(examples),
            strategy_config=config,
            diagnostics=eval_snapshots.get(strategy.name),
        ))
    return results


def _record_snapshot(
    context: GalileoContext,
    strategy_name: str,
    example: GalileoExample,
    ranked: list[str],
    *,
    extra: dict[str, object] | None = None,
) -> None:
    snapshot = {
        "query_id": example.query_id,
        "question": example.question,
        "dataset_name": example.dataset_name,
        "relevant_sentence_keys": list(example.relevant_sentence_keys),
        "utilized_sentence_keys": list(example.utilized_sentence_keys),
        "expected_relevant_ids": sorted(relevance_by_query([example], mode="relevant")[example.query_id]),
        "expected_utilized_ids": sorted(relevance_by_query([example], mode="utilized")[example.query_id]),
        "ranked_ids": ranked,
    }
    if extra:
        snapshot.update(extra)
    context.eval_snapshots.setdefault(strategy_name, []).append(snapshot)


def _strategy_config(strategy: GalileoStrategy) -> dict[str, object]:
    return {
        "retrieval_backend": "lexical",
        "doc_first_enabled": isinstance(strategy, DocFirstLexicalSentenceStrategy),
        "shared_evidence_selector": isinstance(strategy, SharedEvidenceSelectorSentenceStrategy),
        "relevance_modes": ["relevant", "utilized"],
    }


def _rank_keyword_sentences(example: GalileoExample) -> list[str]:
    query_tokens = _tokens(example.question)
    scored = [
        (
            _token_overlap(query_tokens, _tokens(sentence.text)),
            sentence_note_id(example.query_id, sentence.key),
        )
        for sentence in example.sentences
    ]
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [note_id for score, note_id in scored if score > 0] or [note_id for _, note_id in scored]


def _rank_doc_first_sentences_from_example(example: GalileoExample) -> list[str]:
    query_tokens = _tokens(example.question)
    doc_scores = [
        (_token_overlap(query_tokens, _tokens(document)), doc_index)
        for doc_index, document in enumerate(example.documents)
    ]
    doc_scores.sort(key=lambda item: (-item[0], item[1]))
    ranked: list[str] = []
    for _, doc_index in doc_scores:
        sentences = [
            sentence for sentence in example.sentences
            if sentence.document_index == doc_index
        ]
        sentences.sort(key=lambda sentence: (
            -_token_overlap(query_tokens, _tokens(sentence.text)),
            sentence.key,
        ))
        ranked.extend(sentence_note_id(example.query_id, sentence.key) for sentence in sentences)
    return ranked


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[A-Za-z0-9_+-]+", text.lower())
        if len(token) >= 3 and token not in _STOPWORDS
    }


def _token_overlap(query_tokens: set[str], candidate_tokens: set[str]) -> int:
    return len(query_tokens & candidate_tokens)


_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was",
    "were", "which", "what", "how", "why", "when", "where", "who", "may",
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Galileo RAGBench retrieval evals.")
    parser.add_argument("--strategy", action="append", dest="strategies", choices=list_strategy_names())
    parser.add_argument("--subset", default="covidqa")
    parser.add_argument("--split", default="test", choices=["train", "validation", "test"])
    parser.add_argument("--num-queries", type=int, default=10)
    parser.add_argument("--seed", type=int, default=13)
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--output", type=Path, default=Path("evals/galileo_ragbench/results/latest.json"))
    args = parser.parse_args()

    strategies = args.strategies or list_strategy_names()
    results = run_galileo_ragbench(
        strategy_names=strategies,
        subset=args.subset,
        split=args.split,
        num_queries=args.num_queries,
        seed=args.seed,
        limit=args.limit,
    )
    payload = [result.as_dict() for result in results]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    for result in results:
        print(f"\n{result.strategy}")
        print("Relevant:")
        print(result.relevant_report.summary())
        print("Utilized:")
        print(result.utilized_report.summary())


if __name__ == "__main__":
    main()
