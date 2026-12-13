"""Independently grade sealed answers with the official question-type prompts."""

from __future__ import annotations

from collections.abc import Mapping
import json
from pathlib import Path
import runpy
from urllib.parse import urlsplit

from openai import APIError, OpenAI
from pydantic import BaseModel

from evals.longDS.run_longds_harness import write_record
from evals.run_deepseek_harness import sha256

from .data import JUDGE_REVISION, JUDGE_SHA256, RECORD_CASE, Sample

SIDES = ("personal", "deepseek")
JUDGE_OUTPUT_LIMIT = 256


class Grade(BaseModel):
    answer: str
    passed: bool
    judge_response: str
    usage: int | None


class Judge:
    def __init__(self, source: Path, values: Mapping[str, str | None]) -> None:
        judge_source = source / "evaluate_qa.py"
        if sha256(judge_source) != JUDGE_SHA256:
            raise ValueError(f"Expected evaluate_qa.py at revision {JUDGE_REVISION}")
        self.prompt = runpy.run_path(str(judge_source))["get_anscheck_prompt"]
        self.model = values.get("LONGDS_JUDGE_MODEL")
        endpoint = values.get("LONGDS_JUDGE_BASE_URL")
        key = values.get("LONGDS_JUDGE_API_KEY")
        if not self.model or not endpoint or not key:
            raise ValueError("Expected LONGDS_JUDGE_MODEL, LONGDS_JUDGE_BASE_URL and LONGDS_JUDGE_API_KEY")
        self.extra_body = json.loads(values.get("LONGDS_JUDGE_EXTRA_BODY") or "{}")
        self.client = OpenAI(base_url=endpoint, api_key=key, max_retries=0, timeout=180)
        self.identity = {
            "upstream_revision": JUDGE_REVISION,
            "upstream_sha256": JUDGE_SHA256,
            "model": self.model,
            "host": urlsplit(endpoint).hostname,
            "max_tokens": JUDGE_OUTPUT_LIMIT,
            "temperature": 0,
        }

    def __call__(self, sample: Sample, answer: str) -> Grade:
        prompt = self.prompt(sample.question_type, sample.question, sample.answer, answer, sample.abstention)
        result = self.client.chat.completions.create(
            model=self.model, messages=[{"role": "user", "content": prompt}],
            temperature=0, max_tokens=JUDGE_OUTPUT_LIMIT, extra_body=self.extra_body,
        )
        response = (result.choices[0].message.content or "").strip()
        if response.casefold() not in {"yes", "no"}:
            raise ValueError(f"Invalid binary judge output: {response!r}")
        return Grade(answer=answer, passed=response.casefold() == "yes", judge_response=response,
                     usage=result.usage.total_tokens if result.usage else None)


def score(source: Path, values: Mapping[str, str | None], samples: tuple[Sample, ...],
          capture: Path, output: Path, query_ids: list[str], sides: tuple[str, ...]) -> dict:
    judge = Judge(source, values)
    write_record(output / "judge.json", judge.identity)
    try:
        calibration_case = next(item for item in samples if item.question_id == RECORD_CASE)
        controls = (judge(calibration_case, "25 minutes and 50 seconds."),
                    judge(calibration_case, "27 minutes and 12 seconds."))
        write_record(output / "calibration.json", [item.model_dump(mode="json") for item in controls])
        if tuple(item.passed for item in controls) != (True, False):
            raise RuntimeError("LongMemEval judge rejected its scoring controls")
        results = {}
        for sample in samples:
            if sample.question_id not in query_ids:
                continue
            detail = {}
            for side in sides:
                path = capture / sample.question_id / side / "delivery.json"
                delivery = json.loads(path.read_bytes()) if path.is_file() else None
                row = {"status": "not_run" if delivery is None else delivery["reason"], "grade": None}
                if delivery and delivery["completed"] and delivery["answer"].strip():
                    try:
                        row["grade"] = judge(sample, delivery["answer"]).model_dump(mode="json")
                    except (APIError, ValueError, OSError, RuntimeError) as error:
                        row["grader_error"] = str(error)
                detail[side] = row
            results[sample.question_id] = detail
            write_record(output / f"{sample.question_id}.json", detail)
        summary = {
            "cases": results,
            "scored_pairs": sum(sides == SIDES and all(pair[side]["grade"] is not None for side in sides) for pair in results.values()),
            "scored": {side: sum(pair[side]["grade"] is not None for pair in results.values()) for side in sides},
            "passed": {side: sum(bool((pair[side]["grade"] or {}).get("passed")) for pair in results.values())
                       for side in sides},
        }
        write_record(output / "summary.json", summary)
        return summary
    finally:
        judge.client.close()
