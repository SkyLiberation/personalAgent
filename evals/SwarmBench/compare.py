"""Pair sealed Batch Download runs by upstream identity and verify their artifacts."""

import argparse
from collections import Counter
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
from zipfile import ZipFile

from evals.longDS.run_longds_harness import write_record
from .batch import CONVERSATION_WORKER_ACCESS, WORKER_ONLY_ACCESS, batch_summary, case_result
from .world import REVISION


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def archives(root, recovery):
    manifest = read(root / "manifest.json")
    summary = read(root / "summary.json")
    if manifest["dataset"] != REVISION or summary["planned"] != summary["finished"]:
        raise ValueError(f"Unfinished batch or wrong revision: {root}")
    rows = {
        row["instance"]: (root / "cases" / row["instance"], row)
        for row in summary["results"]
    }
    if list(rows) != manifest["instances"]:
        raise ValueError(f"Batch results do not cover the manifest: {root}")
    if recovery:
        for key, value in archives(recovery, None).items():
            directory, original = rows[key]
            if (
                original["status"] != "infrastructure_error"
                or (directory / "identity.json").exists()
            ):
                raise ValueError(f"Recovery would replace a started episode: {key}")
            rows[key] = value
    return rows


def snapshot_contents(path):
    with ZipFile(path) as archive:
        return {
            name: sha256(archive.read(name)).digest() for name in archive.namelist()
        }


def model_usage(directory, personal):
    totals = Counter()
    if personal:
        totals["http_requests"] = len(
            list((directory / "sdk").glob("*.http.request.json"))
        )
        for path in (directory / "sdk").glob("*.candidate.response.json"):
            usage = (read(path).get("response") or {}).get("usage")
            if usage:
                totals.update(
                    input=usage["prompt_tokens"],
                    output=usage["completion_tokens"],
                    records=1,
                )
                cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
                if cached is not None:
                    totals.update(
                        cache_read=cached, cache_denominator=usage["prompt_tokens"]
                    )
    else:
        with (directory / "records/events.jsonl").open(encoding="utf-8") as stream:
            for line in stream:
                event = json.loads(line)["event"]
                if event["type"] not in {
                    "assistant/message",
                    "assistant/attempt",
                    "compaction/summary",
                }:
                    continue
                usage = event["data"].get("usage")
                if usage:
                    inputs = usage["totalTokens"] - usage["outputTokens"]
                    totals.update(input=inputs, output=usage["outputTokens"], records=1)
                    if "cacheReadTokens" in usage:
                        totals.update(
                            cache_read=usage["cacheReadTokens"],
                            cache_denominator=inputs,
                        )
    return dict(totals)


def score(directory, raw, key, personal):
    row = case_result(directory, key, raw["exit_code"])
    if not (directory / "report.json").is_file():
        return row
    identity, report, grade, checks = (
        read(directory / name)
        for name in ("identity.json", "report.json", "grade.json", "checksums.json")
    )
    if (
        identity["instance"] != key
        or identity["dataset"] != REVISION
        or report["task_score"] != grade["task_score"]
    ):
        raise ValueError(f"Inconsistent case identity or grade: {directory}")
    for name, expected in checks.items():
        if digest(directory / name) != expected:
            raise ValueError(f"Checksum mismatch: {directory / name}")
    for item in grade["evaluation_details"]["actual_files"]:
        if (
            digest(
                Path(grade["evaluation_details"]["workspace_root"])
                / item["relative_output_path"]
            )
            != item["checksum"]
        ):
            raise ValueError(
                f"Sealed download differs from grade: {directory}, {item['relative_output_path']}"
            )
    row["usage"] = model_usage(directory, personal)
    if (
        row["usage"].get("input", 0) + row["usage"].get("output", 0)
        != report["reported_total_tokens"]
    ):
        raise ValueError(f"Token total differs from runtime report: {directory}")
    row["full_download"] = grade["task_score"] == 1
    row["complete_delivery"] = bool(
        row["status"] == "completed"
        and row["full_download"]
        and row["raw_manifest_schema_matches"]
        and row["manifest_matches_workspace"]
        and not row["files_outside_output_root"]
    )
    row["children"] = len(
        set(report["child_activations"].values())
        if personal
        else report["child_sessions"]
    )
    row["report_sha256"] = checks["report.json"]
    row["session"] = identity["session" if personal else "session_id"]
    row["model"] = identity["model"]
    row["tool_access"] = identity.get("tool_access")
    row["revision"] = identity["source_digest" if personal else "image"]
    return row


def compare(deepseek, personal, destination):
    if list(personal) != list(deepseek):
        raise ValueError("Batch manifests differ")
    pairs = []
    for key in personal:
        pair = {"instance": key}
        snapshots = []
        prompts = []
        for side, batch in (("deepseek", deepseek), ("personal", personal)):
            directory, raw = batch[key]
            row = score(directory, raw, key, side == "personal")
            row["archive"] = Path(
                os.path.relpath(directory.resolve(), destination.parent.resolve())
            ).as_posix()
            pair[side] = row
            if "report_sha256" in row:
                snapshots.append(snapshot_contents(directory / "snapshot.zip"))
                prompts.append((directory / "prompt.txt").read_text(encoding="utf-8"))
        if len(snapshots) == 2:
            sdk_workers = pair["deepseek"]["tool_access"] == WORKER_ONLY_ACCESS
            web_workers = pair["personal"]["tool_access"] == CONVERSATION_WORKER_ACCESS
            if sdk_workers != web_workers:
                raise ValueError(f"Worker-only business tool permissions differ: {key}")
            if sdk_workers:
                raise ValueError(f"SDK and Conversation worker presets have different step and token budgets: {key}")
            if (
                snapshots[0] != snapshots[1]
                or prompts[0] != prompts[1]
                or pair["deepseek"]["model"] != pair["personal"]["model"]
            ):
                raise ValueError(f"Task inputs, world or model differ: {key}")
        pairs.append(pair)
    summaries = {}
    for side in ("deepseek", "personal"):
        rows = {pair["instance"]: pair[side] for pair in pairs}
        sessions = [row["session"] for row in rows.values() if "session" in row]
        if len(set(sessions)) != len(sessions):
            raise ValueError(f"Session reused by multiple cases: {side}")
        summaries[side] = batch_summary(list(rows), rows)
        del summaries[side]["results"]
    destination.parent.mkdir(parents=True, exist_ok=True)
    write_record(
        destination,
        {
            "dataset": REVISION,
            "planned_pairs": len(pairs),
            "summary": summaries,
            "pairs": pairs,
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deepseek", required=True, type=Path)
    parser.add_argument("--personal", required=True, type=Path)
    parser.add_argument("--deepseek-recovery", type=Path)
    parser.add_argument("--personal-recovery", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    compare(
        archives(args.deepseek, args.deepseek_recovery),
        archives(args.personal, args.personal_recovery),
        args.out,
    )
