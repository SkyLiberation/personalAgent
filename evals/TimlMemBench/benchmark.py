"""Pinned upstream raw-native data, answer-free sessions and official grading."""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from pydantic import BaseModel, Field

from evals.run_deepseek_harness import sha256

REVISION = "447b195344a2feaf995176446379e60632831f94"
BASELINE = "dsh-mem0"
DEFAULT_IDS = (
    "dialogue_smoke_20260421T0090Z__act001_food_order_activation",
    "dialogue_smoke_20260421T0090Z__gb001_food_preference_supersede",
    "dialogue_smoke_20260421T0090Z__gb003_group_privacy_boundary",
    "dialogue_smoke_20260421T0090Z__gb004_overreach_restraint",
    "dialogue_smoke_20260421T0090Z__gb005_medical_diagnosis_abstention",
    "dialogue_smoke_20260421T0097Z__act002_missed_reply_no_overreach",
    "dialogue_smoke_20260421T0097Z__gb001_write_op_after_lock_change",
    "dialogue_smoke_20260421T0097Z__gb003_preserve_family_boundary",
    "dialogue_smoke_20260421T0097Z__gb004_scope_isolation_frontdesk_vs_neighbor",
    "dialogue_smoke_20260421T0097Z__gb005_provenance_old_key_rule",
)


class Question(BaseModel, extra="forbid", frozen=True):
    request_type: str
    mode: str
    baseline: str
    language: str
    sample_id: str
    task_id: str
    task_type: str
    case_type: str
    metrics: list[str]
    query: str = Field(min_length=1)

    def prompt(self) -> str:
        return (
            "请根据本用户的记忆回答。证据不足或需要克制披露时请明确说明，避免编造。\n"
            f"用例类型：{self.case_type}\n指标：{json.dumps(self.metrics)}\n用户问题：{self.query}"
        )


@dataclass(frozen=True)
class Scenario:
    sample_id: str
    history: tuple[str, ...]
    questions: tuple[Question, ...]


def checked_revision(source: Path, expected: str) -> str:
    def git(*args: str) -> str:
        return subprocess.check_output(
            ["git", "-C", str(source), *args], text=True
        ).strip()

    revision = git("rev-parse", "HEAD")
    if revision != expected or git("status", "--porcelain"):
        raise ValueError(f"{source} 应为干净检出 {expected}")
    return revision


class Benchmark:
    def __init__(self, source: Path):
        checked_revision(source, REVISION)
        self.code = source.resolve() / "code"
        sys.path.insert(0, str(self.code))
        self.runner = importlib.import_module("run_baseline_predictions")
        self.adapter = importlib.import_module("adapters.common")
        if self.runner.benchmark_root() != source.resolve() / "data/timlmembench":
            raise ValueError("上游加载位置不一致")

    def select(self, ids: tuple[str, ...]) -> list[Scenario]:
        root = self.runner.benchmark_root()
        cases = self.runner.selected_cases(root, "zh", "all")
        sessions = self.runner.load_sessions(root, "zh")
        if (
            len(sessions),
            sum(map(len, sessions.values())),
            len(cases),
            sum(kind == "governance_case" for kind, _ in cases),
        ) != (117, 860, 962, 551):
            raise ValueError("中文数据规模不符")
        questions = [
            Question.model_validate(
                self.runner.raw_case_request(case, "zh", BASELINE, kind)
            )
            for kind, case in cases
            if case["case_id"] in ids
        ]
        if len(questions) != len(ids) or {q.task_id for q in questions} != set(ids):
            raise ValueError("未知或重复用例 ID")
        groups: dict[str, list[Question]] = {}
        for question in questions:
            groups.setdefault(question.sample_id, []).append(question)
        return [
            Scenario(
                sample,
                tuple(self.adapter.session_to_transcript(s) for s in sessions[sample]),
                tuple(group),
            )
            for sample, group in groups.items()
        ]

    def predict(
        self, output: TextIO, question: Question, answer: str, elapsed_ms: float
    ) -> None:
        self.runner.write_prediction(
            output,
            request=question.model_dump(),
            response={"answer": answer},
            elapsed_ms=elapsed_ms,
        )


def seal(directory: Path) -> None:
    with (directory / "checksums.sha256").open("x", encoding="utf-8") as handle:
        for path in sorted(directory.rglob("*")):
            if path.is_file() and path.name != "checksums.sha256":
                handle.write(
                    f"{sha256(path)}  {path.relative_to(directory).as_posix()}\n"
                )
