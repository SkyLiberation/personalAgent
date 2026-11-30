"""Select the fixed LongMemEval-S sample and project answer-free histories."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, model_validator

from evals.run_deepseek_harness import sha256

DATA_REVISION = "98d7416c24c778c2fee6e6f3006e7a073259d48f"
DATA_SHA256 = "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"
JUDGE_REVISION = "9e0b455f4ef0e2ab8f2e582289761153549043fc"
JUDGE_SHA256 = "ecce9c4c79dc89d99534ac17b383a5cbb5b9f0c69ee98adaf0684742e3d95251"
RECORD_CASE = "6a1eabeb"
OTHER_TYPES = ("multi-session", "temporal-reasoning", "single-session-user")


class Message(BaseModel):
    role: str
    content: str


class HistorySession(BaseModel):
    session_id: str
    date: str
    messages: tuple[Message, ...]


class Sample(BaseModel):
    question_id: str
    question_type: str
    question: str
    question_date: str
    answer: str | int | float
    haystack_dates: tuple[str, ...]
    haystack_sessions: tuple[tuple[Message, ...], ...]

    @model_validator(mode="after")
    def validate_history(self) -> Sample:
        if not self.haystack_sessions or len(self.haystack_dates) != len(self.haystack_sessions):
            raise ValueError("LongMemEval question has incomplete session dates")
        return self

    @property
    def abstention(self) -> bool:
        return self.question_id.endswith("_abs")

    @property
    def dated_question(self) -> str:
        return f"[{self.question_date}] {self.question}"

    @property
    def history(self) -> tuple[HistorySession, ...]:
        return tuple(
            HistorySession(session_id=f"session-{index:02}", date=date, messages=messages)
            for index, (date, messages) in enumerate(zip(self.haystack_dates, self.haystack_sessions, strict=True), 1)
        )


def load_samples(source: Path) -> tuple[Sample, ...]:
    path = source / "longmemeval_s_cleaned.json"
    if sha256(path) != DATA_SHA256:
        raise ValueError(f"Expected the LongMemEval-S data at revision {DATA_REVISION}")
    with path.open(encoding="utf-8") as handle:
        rows = json.load(handle)
    if len(rows) != 500 or len({row["question_id"] for row in rows}) != 500:
        raise ValueError("Expected 500 distinct LongMemEval-S questions")
    selected = [
        next(row for row in rows if row["question_id"] == RECORD_CASE),
        *(next(row for row in rows if row["question_type"] == kind and not row["question_id"].endswith("_abs"))
          for kind in OTHER_TYPES),
        next(row for row in rows if row["question_id"].endswith("_abs")),
    ]
    return tuple(Sample.model_validate(row) for row in selected)
