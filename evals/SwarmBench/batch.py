"""Run the selected upstream catalog through the ordinary single-episode CLI."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import subprocess
import sys

from evals.longDS.run_longds_harness import write_record
from evals.linux_product import IMAGE as LINUX_WEB_IMAGE
from .world import REVISION

WORKER_ONLY_ACCESS = "sdk-worker-preset"
CONVERSATION_WORKER_ACCESS = "conversation-worker-preset"
WORKER_PRESET = "swarmbench-worker"


def run_case(args, instance: str) -> dict:
    directory = args.out / "cases" / instance
    command = [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "evals.SwarmBench.run",
        "--instance",
        instance,
        "--out",
        str(directory),
        "--source",
        str(args.source),
        "--model-env",
        str(args.model_env),
        "--agent",
        getattr(args, "agent", "deepseek"),
    ]
    if getattr(args, "agent", "deepseek") == "deepseek":
        command.extend(["--image", args.image])
    with (args.out / "logs" / f"{instance}.log").open("wb") as log:
        process = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
    return case_result(directory, instance, process.returncode)


def delivery_fields(out: Path, metrics: dict, answer: str) -> dict:
    downloads = out / "downloads"
    output_root = Path(metrics["evaluation_details"]["workspace_root"]).resolve()
    outside_output = sorted(
        path.relative_to(downloads).as_posix()
        for path in downloads.rglob("*")
        if path.is_file() and not path.resolve().is_relative_to(output_root)
    )
    try:
        raw_manifest = json.loads(answer)
    except ValueError:
        raw_manifest = None
    return {
        "raw_answer_is_json_object": isinstance(raw_manifest, dict),
        "files_outside_output_root": outside_output,
    }


def case_result(directory: Path, instance: str, exit_code: int) -> dict:
    record = directory / "report.json"
    if not record.exists():
        return {
            "instance": instance,
            "status": "infrastructure_error",
            "exit_code": exit_code,
        }
    report = json.loads(record.read_bytes())
    if report["instance"] != instance:
        raise ValueError(f"Report identity mismatch for {instance}")
    reason = report["finish_reason"]
    if report.get("completed", report.get("sdk_completed")):
        status = "orchestration_failed" if report.get("orchestration_passed") is False else "completed"
    elif reason == "timeout" and report["model_usage_events"]:
        status = "timeout"
    elif "disposition" in report and reason in {"limitation", "question_required"}:
        status = reason
    else:
        status = "execution_error"
    manifest_schema_matches = False
    if report["raw_answer_is_json_object"]:
        manifest = json.loads((directory / "answer.txt").read_bytes())
        files = manifest.get("downloaded_files")
        manifest_schema_matches = (
            set(manifest) == {"downloaded_files"}
            and isinstance(files, list)
            and all(
                isinstance(item, dict)
                and set(item) == {"relative_output_path"}
                and isinstance(item["relative_output_path"], str)
                for item in files
            )
        )
    return {
        "instance": instance,
        "status": status,
        "finish_reason": reason,
        "exit_code": exit_code,
        "task_score": report["task_score"],
        "manifest_matches_workspace": report["manifest_matches_workspace"],
        "raw_answer_is_json_object": report["raw_answer_is_json_object"],
        "raw_manifest_schema_matches": manifest_schema_matches,
        "files_outside_output_root": len(report["files_outside_output_root"]),
        "correct_file_count": report["correct_file_count"],
        "required_file_count": report["required_file_count"],
        "reported_total_tokens": report["reported_total_tokens"],
        "wall_seconds": report["wall_seconds"],
    }


def batch_summary(instances: list[str], results: dict) -> dict:
    rows = [results[key] for key in instances if key in results]
    scored = [
        row
        for row in rows
        if row["status"]
        in {
            "completed",
            "orchestration_failed",
            "timeout",
            "limitation",
            "question_required",
        }
    ]
    passed = sum(
        row["status"] == "completed" and row["task_score"] == 1 for row in scored
    )
    return {
        "planned": len(instances),
        "finished": len(rows),
        "scored": len(scored),
        "full_downloads": sum(row["task_score"] == 1 for row in scored),
        "passed": passed,
        "complete_user_results": sum(
            row["status"] == "completed"
            and row["task_score"] == 1
            and row["raw_manifest_schema_matches"]
            and row["manifest_matches_workspace"]
            and not row["files_outside_output_root"]
            for row in scored
        ),
        "status_counts": dict(Counter(row["status"] for row in rows)),
        "mean_task_score_scored": (
            sum(row["task_score"] for row in scored) / len(scored) if scored else None
        ),
        "results": rows,
    }


def run_batch(args, instances: list[str]) -> bool:
    args.out.mkdir(parents=True, exist_ok=False)
    (args.out / "logs").mkdir()
    write_record(
        args.out / "manifest.json",
        {
            "dataset": REVISION,
            "task": "batch_download",
            "instances": instances,
            "jobs": args.jobs,
            "agent": getattr(args, "agent", "deepseek"),
            "image": args.image
            if getattr(args, "agent", "deepseek") == "deepseek"
            else LINUX_WEB_IMAGE,
        },
    )
    results = {}

    write_record(args.out / "summary.json", batch_summary(instances, results))
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        pending = {pool.submit(run_case, args, case): case for case in instances}
        for future in as_completed(pending):
            case = pending[future]
            try:
                results[case] = future.result()
            except (OSError, ValueError, KeyError) as exc:
                results[case] = {
                    "instance": case,
                    "status": "infrastructure_error",
                    "error": str(exc),
                }
            write_record(args.out / "summary.json", batch_summary(instances, results))
            print(
                f"{len(results)}/{len(instances)} {case} {results[case]['status']}",
                flush=True,
            )
    return all(
        row.get("exit_code") == 0 and row["status"] == "completed"
        for row in results.values()
    )
