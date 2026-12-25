"""Summarize sealed MS-Eval captures and the independent Gym scores, without calling a model."""

import argparse
from collections import Counter
from importlib import import_module
import json
from pathlib import Path, PurePosixPath
from statistics import median

from evals.longDS.run_longds_harness import write_record
from evals.run_deepseek_harness import sha256
from . import personal_audit
from .batch import inputs
from .gym import sample
from .evidence import ARTIFACTS, _sessions, dispatches, successful, has_output, model_steps
from .run import ARMS, GYM_REVISION, SUITE_REVISION, source
from .runtime import CASE


def read(path: Path):
    return json.loads(path.read_bytes())


def paper_writers(directory: Path, audit: dict) -> dict:
    """Recheck the original paper task's explicit one-child-per-file instruction."""
    writes = {name: [] for name in ARTIFACTS}
    for sid, (_, events) in _sessions(directory).items():
        for call in dispatches(events):
            tool = call["name"].removeprefix("mcp__mseval__")
            if tool != "pptx__save_presentation" and not (
                tool.startswith("excel__") and not tool.startswith(("excel__read_", "excel__get_", "excel__list_"))
            ):
                continue
            args = call["arguments"]
            name = PurePosixPath(args.get("filepath") or args.get("file_path") or "").name
            if name in writes:
                writes[name].append((sid, successful(call)))
    result = {}
    owners = set()
    for name, actions in writes.items():
        writers = {sid for sid, _ in actions}
        owners.update(writers)
        result[name] = (len(writers) == 1 and writers <= audit["selected"].keys()
                        and any(ok for _, ok in actions) and has_output(directory, name))
    result["distinct_children"] = all(result.values()) and len(owners) == len(writes)
    return result


def usage(directory: Path) -> Counter:
    counts = Counter()
    for path in (directory / "runtime-records/sessions").rglob("session*.jsonl"):
        with path.open(encoding="utf-8") as stream:
            next(stream, None)
            for line in stream:
                event = json.loads(line)
                if event["type"] not in ("assistant/message", "assistant/attempt", "compaction/summary"):
                    continue
                data = event["data"]
                data_usage = data.get("usage") or next((
                    entry["chunk"]["usage"] for entry in reversed(data.get("stream", []))
                    if entry.get("chunk", {}).get("type") == "usage"
                ), None)
                if not data_usage or "outputTokens" not in data_usage or "inputTokens" not in data_usage:
                    counts["unknown"] += 1
                    continue
                cached = data_usage.get("cacheReadTokens", 0)
                counts["cached"] += cached
                counts["input"] += data_usage["inputTokens"] + cached + data_usage.get("cacheWriteTokens", 0)
                counts["output"] += data_usage["outputTokens"]
    return counts


def aggregate(records: list[dict]) -> dict:
    valid = [r for r in records if r["valid"]]
    times = [r["seconds"] for r in records if r["seconds"] is not None]
    roles = Counter(role for r in records for role in r["roles"])
    totals = Counter()
    for row in records:
        totals.update(row["usage"])
    return {
        "attempted": len(records), "valid": len(valid), "passed": sum(r["score"] for r in valid),
        "submitted": sum(r["submitted"] for r in records),
        "passed_and_submitted": sum(r["submitted"] and r["score"] for r in valid),
        "delegated": sum(bool(r["roles"]) for r in records),
        "children": sum(len(r["roles"]) for r in records),
        "verified_children": sum(r["verified_children"] for r in records),
        "ptc_dispatches": sum(r["ptc_dispatches"] for r in records),
        "routed": sum(r["routing_verified"] for r in records),
        "settled": sum(r["delegation_verified"] for r in records),
        "roles": dict(roles), "usage": dict(totals), "steps": sum(r["steps"] for r in records),
        "timed": len(times), "median_seconds": median(times) if times else None, "sum_seconds": round(sum(times), 2),
        "terminal": dict(Counter(r["terminal"] for r in records)),
    }


def summarize(upstream: Path, runs: list[Path]) -> dict:
    gym, _ = source(upstream.resolve())
    cohort = read(runs[0] / "plan.json").get("cohort", "original")
    expected = sample(gym, cohort)
    needed = set((upstream / "data/task_categories/cluster_by_delegation/need_subagent/need_subagent.txt"
                  ).read_text(encoding="utf-8").splitlines())
    rows = {}
    attempts = []
    intervals = []
    identity = None
    archive = import_module("evals.BrowseComp-Plus.run")
    for run in runs:
        archive.require_seal(run)
        plan = read(run / "plan.json")
        if plan["gym_revision"] != GYM_REVISION or plan["ms_eval_revision"] != SUITE_REVISION:
            raise ValueError("Incompatible MS-Eval revision")
        if plan["preflight_only"] or plan["agent"] not in ARMS:
            raise ValueError(f"Not a live run: {run}")
        personal = plan["agent"] == "personal"
        binding = {key: value for key, value in plan.items() if key not in {"tasks", "code"}}
        if identity is not None and identity != binding:
            raise ValueError("Incompatible batch configuration")
        identity = binding
        planned = {t["id"]: t for t in plan["tasks"]}
        if len(planned) != len(plan["tasks"]) or not planned.keys() <= set(expected):
            raise ValueError("Invalid task manifest")
        for name, task in planned.items():
            if task != inputs(gym, name, cohort, plan["agent"]):
                raise ValueError(f"Task input mismatch: {name}")
        for result in read(run / "report.json")["rows"]:
            name = result["id"]
            directory = run / name
            if name not in planned or result != read(directory / "report.json"):
                raise ValueError(f"Unrecognized result {name}")
            prompt = directory / "question.txt"
            if (result["stage"] != "prepare" or prompt.exists()) and sha256(prompt) != planned[name]["prompt"]:
                raise ValueError(f"Archived prompt mismatch: {name}")
            intervals += [(result["started"], 1), (result["ended"], -1)]
            audit_file = directory / "role-audit.json"
            audit = read(audit_file) if audit_file.exists() else {}
            if personal and name == CASE and audit:
                audit["paper_files"] = personal_audit.audit(directory.resolve(), paper=True)["paper_files"]
            delivery = result.get("delivery", {})
            if plan["agent"] == "deepagents":
                metrics_file = directory / "deepagents-metrics.json"
                metrics = read(metrics_file) if metrics_file.exists() else {}
                counts = Counter(metrics.get("usage", {}))
                audit = {"selected": dict(enumerate(metrics.get("roles", [])))}
            else:
                counts = personal_audit.usage(directory) if personal else usage(directory)
            budget_file = directory / "runtime-records/budget.json"
            budget = read(budget_file) if budget_file.exists() else {}
            if plan["agent"] == "deepseek" and plan["budget"] is None and budget_file.exists():
                raise ValueError(f"Unexpected tree budget: {name}")
            if "budget" in result and result["budget"] != budget:
                raise ValueError(f"Inconsistent budget record: {name}")
            if budget and counts["input"] + counts["output"] != budget["tokens"]:
                raise ValueError(f"Inconsistent tree usage: {name}")
            if name in rows and (rows[name]["valid"] or rows[name]["ended"] > result["started"]):
                raise ValueError(f"Duplicate or out-of-order sample: {name}")
            if plan["agent"] == "deepseek":
                steps = budget["steps"] if budget else model_steps(directory)
                if delivery and delivery["model_steps"] != steps:
                    raise ValueError(f"Inconsistent model step count: {name}")
            else:
                steps = sum(1 for _ in (directory / "sdk").glob("*.http.request.json"))
            if personal:
                checked = sum(child["verified"] for child in audit.get("dynamic", {}).values())
                dispatched = sum(audit.get("dispatches", {}).values())
            else:
                sessions = audit.get("sessions", {})
                checked = sum(s["binding"] and s["tools"] and s["context"]
                              for sid, s in sessions.items() if sid in audit["selected"])
                dispatched = sum(s["dispatches"] for s in sessions.values())
            rows[name] = {
                "verified_children": checked, "ptc_dispatches": dispatched,
                "paper_files": (paper_writers(directory, audit) if plan["agent"] == "deepseek" and name == CASE and audit
                                else audit.get("paper_files")),
                "child_audit": audit,
                "id": name, "run": str(run), "need": name in needed, "score": result["score"],
                "valid": result["stage"] == "finished" and result["score"] in (0, 1),
                "terminal": delivery.get("reason", result["stage"]), "submitted": result.get("submitted", False),
                "roles": list(audit.get("selected", {}).values()),
                "routing_verified": bool(audit.get("preset_selection_verified")),
                "delegation_verified": bool(audit.get("delegation_verified")),
                "steps": steps, "usage": dict(counts), "seconds": result.get("seconds"),
                "ended": result["ended"], "error": result.get("error"),
            }
            attempts.append(rows[name])
    samples = [rows[name] for name in expected if name in rows]
    active = peak = 0
    for _, event in sorted(intervals):
        active += event
        peak = max(active, peak)
    if peak > min(identity["jobs"], 4 if identity["agent"] == "personal" else 3):
        raise ValueError("Exceeded the task concurrency limit")
    return {"planned": len(expected), "total": aggregate(samples), "all_attempts": aggregate(attempts),
            "scored": aggregate([r for r in samples if r["valid"]]),
            "need": aggregate([r for r in samples if r["need"]]),
            "no_need": aggregate([r for r in samples if not r["need"]]), "peak_tasks": peak,
            "missing": [name for name in expected if name not in rows],
            "pending": [name for name in expected if name not in rows or not rows[name]["valid"]],
            "rows": samples}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("runs", type=Path, nargs="+")
    args = parser.parse_args()
    if args.output.exists() or any(args.output.resolve().is_relative_to(d.resolve()) for d in args.runs):
        parser.error("Use a new output file outside the sealed runs")
    result = summarize(args.upstream, args.runs)
    write_record(args.output, result)
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
