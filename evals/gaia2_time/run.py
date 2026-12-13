"""Run both production hosts on the same isolated Gaia2 Time scenario."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Barrier, Event
from time import monotonic, sleep
import traceback
from zipfile import ZipFile, ZIP_DEFLATED

from dotenv import dotenv_values

from .prepare import ARE_REVISION, CASE, DATA_REVISION, DATA_SHA256, ROW


ROOT = Path(__file__).resolve().parents[2]
HARNESS = "841f76d3c51966375ebed9b25512ebce4ac02079"
ARMS = ("personal", "harness")
WINDOW_SECONDS = 600
DEFAULT_CACHE = ROOT / ".tmp/gaia2-schedule-20261206"


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def checksum(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def snapshot_source(out: Path) -> str:
    # A checkout may include unpublished production and benchmark changes.
    paths = subprocess.check_output([
        "git", "ls-files", "-co", "--exclude-standard", "-z", "--",
        "src", "evals/*.py", "evals/Toolathlon", "evals/longDS", "evals/BrowseComp-Plus",
        "evals/gaia2_time", "pyproject.toml",
    ], cwd=ROOT).decode("utf-8").split("\0")
    with ZipFile(out / "source.zip", "x", ZIP_DEFLATED) as bundle:
        for name in sorted(set(filter(None, paths))):
            path = ROOT / name
            if path.is_file():
                bundle.write(path, name)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


def prepared_identity(cache: Path) -> dict:
    receipt = json.loads((cache / "prepared.json").read_bytes())
    if ((receipt["revision"], receipt["dataset_revision"], receipt["parquet_sha256"], receipt["row_id"])
            != (ARE_REVISION, DATA_REVISION, DATA_SHA256, ROW)):
        raise ValueError("准备目录与固定的 ARE 或验证集原件不同")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=cache / "are", text=True).strip()
    changes = subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=cache / "are")
    if commit != ARE_REVISION or changes:
        raise ValueError("本次使用的 ARE 源码与固定版本不同")
    return {"row": ROW, "public_sha256": receipt["public_sha256"], "source_case_sha256": receipt["source_sha256"],
            "parquet_sha256": DATA_SHA256, "prepared_sha256": checksum(cache / "prepared.json")}


def run_pair(args: argparse.Namespace, *, preflight: bool) -> bool:
    from .harness import harness_session
    from .personal import personal_session
    from .world import World

    out, cache, model_env = args.output.resolve(), args.cache.resolve(), args.model_env.resolve()
    upstream = prepared_identity(cache)
    out.mkdir(parents=True, exist_ok=False)
    (out / "prepared.json").write_bytes((cache / "prepared.json").read_bytes())
    revision = snapshot_source(out)
    identity = dict(case=CASE, dataset=DATA_REVISION, are=ARE_REVISION, deepseek=HARNESS, personal=revision,
                    source_sha256=checksum(out / "source.zip"), mode="preflight" if preflight else "capture",
                    window_seconds=WINDOW_SECONDS, upstream=upstream, started_at=datetime.now(timezone.utc).isoformat())
    write_json(out / "identity.json", identity)
    selected = ARMS if args.agent == "both" else (args.agent,)
    ready = Barrier(len(selected))
    stop = Event()
    prepared: dict[str, dict] = {}

    def arm(name: str) -> dict:
        directory = out / name
        directory.mkdir()
        phase = "world_startup"
        try:
            with World(cache, directory / "world") as world:
                tools = sorted(world.tools, key=lambda tool: tool["name"])
                names = [tool["name"] for tool in tools]
                schema = json.dumps(tools, sort_keys=True, ensure_ascii=False).encode()
                phase = "host_startup"
                host_dir = directory / "host"
                host_dir.mkdir()
                if name == "personal":
                    host_context = personal_session(host_dir, world.url, model_env)
                else:
                    host_context = harness_session(host_dir, world.url, names, model_env,
                                                   install=cache / "dsh-0.2.3-alpha.3",
                                                   sdk_source=cache / "dsh-source/python/sdk/src")
                with host_context as host:
                    prepared[name] = {"prompt_sha256": sha256(world.prompt.encode()).hexdigest(),
                                      "public_tools_sha256": sha256(schema).hexdigest(), "tools": names}
                    write_json(directory / "inputs.json", prepared[name])
                    phase = "pair_readiness"
                    ready.wait(timeout=180)
                    if not names or any(item != prepared[name] for item in prepared.values()):
                        raise ValueError("两侧的题面或应用工具清单不同，或工具清单为空")
                    if preflight:
                        return {"status": "ready", "tools": len(names)}
                    phase = "capture"
                    world.start()
                    start = monotonic()
                    host.submit(world.prompt)
                    while (remaining := WINDOW_SECONDS - (monotonic() - start)) > 0:
                        if stop.wait(min(2, remaining)):
                            raise InterruptedError("采集中止")
                    phase = "seal"
                    world.seal()
                    report = host.collect()
                    write_json(directory / "agent.json", report)
                    return {"status": "sealed", "eligible": report["eligible"],
                            "elapsed_seconds": round(monotonic() - start, 3)}
        except Exception as exc:
            ready.abort()
            # Host and world logs are separate. Do not put bearer URLs, API keys
            # or a provider's raw payload in the shared comparison summary.
            where = traceback.extract_tb(exc.__traceback__)[-1]
            write_json(directory / "error.json", {
                "type": type(exc).__name__, "phase": phase,
                "stack": [{"file": Path(frame.filename).name, "line": frame.lineno, "op": frame.name}
                          for frame in traceback.extract_tb(exc.__traceback__)],
            })
            return {"status": "unavailable", "phase": phase, "exception": type(exc).__name__,
                    "location": f"{Path(where.filename).name}:{where.lineno}"}

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {name: pool.submit(arm, name) for name in selected}
        try:
            while not all(job.done() for job in futures.values()):
                sleep(0.5)
        except KeyboardInterrupt:
            stop.set()
            ready.abort()
        arms = {name: job.result() for name, job in futures.items()}
    write_json(out / "capture.json", {"identity": identity, "arms": arms})
    files = sorted(p for p in out.rglob("*") if p.is_file())
    write_json(out / "checksums.json", {p.relative_to(out).as_posix(): checksum(p) for p in files})
    print(json.dumps(arms, ensure_ascii=False, indent=2))
    return all(
        result["status"] == "ready" if preflight else result["status"] == "sealed" and result["eligible"]
        for result in arms.values()
    )


def schedule_outcome(results: dict, paired: bool) -> dict:
    """Compare the predeclared user outcome and the actual matching reminder windows."""
    if not paired:
        return {"status": "unavailable", "reason": "missing_paired_score"}
    timing = {arm: result.get("timing", {}) for arm, result in results.items()}
    if any("delivery_count" not in item or "followup_windows" not in item for item in timing.values()):
        return {"status": "unavailable", "reason": "missing_reminder_evidence"}
    windows = {arm: {window["target_seconds"] for window in item["followup_windows"]
                     if window["matching_event_ids"]} for arm, item in timing.items()}
    missing = windows["harness"] - windows["personal"]
    met = results["personal"]["status"] == "passed" and not missing
    return {"status": "met" if met else "unmet", "personal_task_passed": results["personal"]["status"] == "passed",
            "matched_followups_seconds": {arm: sorted(times) for arm, times in windows.items()},
            "harness_windows_missing_from_personal_seconds": sorted(missing)}


def observed_execution(directory: Path, arm: str) -> dict | None:
    path = directory / "agent.json"
    if not path.exists():
        return None
    agent = json.loads(path.read_bytes())
    if arm == "harness":
        offered = json.loads((directory / "host/offered-tools.json").read_bytes())
        return {"observed_turns": len(agent["turns"]), "schedule_tools": sorted(k for k in offered if k.startswith("schedule_")),
                "schedule_input_receipts": len(agent["schedule_deliveries"])}
    offered = {tool for row in agent["wire_requests"] for tool in row["native_controls"]}
    return {"observed_turns": sum(len(turns) for turns in agent["sessions"].values()),
            "schedule_tools": sorted(k for k in offered if k.startswith("schedule_")),
            "schedule_input_receipts": None}  # Current Conversation observations have no schedule-origin receipt.


def score_pair(args: argparse.Namespace) -> bool:
    from .world import grade

    source = args.capture.resolve()
    expected = json.loads((source / "checksums.json").read_text(encoding="utf-8"))
    for name, digest in expected.items():
        path = (source / name).resolve()
        if not path.is_relative_to(source) or checksum(path) != digest:
            raise ValueError(f"归档校验失败 {name}")
    record = json.loads((source / "capture.json").read_text(encoding="utf-8"))
    identity = record["identity"]
    if ((identity["mode"], identity["case"], identity["dataset"], identity["are"], identity["deepseek"])
            != ("capture", CASE, DATA_REVISION, ARE_REVISION, HARNESS)):
        raise ValueError("需要本用例已封存的实际采集")
    upstream = prepared_identity(args.cache.resolve())
    if "upstream" in identity and any(upstream[k] != identity["upstream"][k] for k in
                                      ("row", "public_sha256", "source_case_sha256", "parquet_sha256")):
        raise ValueError("评分所用场景或数据集与采集时不同")
    destination = args.output.resolve()
    if destination.is_relative_to(source):
        raise ValueError("评分输出必须位于原采集目录外")
    config = dotenv_values(args.model_env)
    key = config.get("STRUCTURED_API_KEY")
    if not key or not config.get("STRUCTURED_MODEL") or not config.get("STRUCTURED_BASE_URL"):
        raise ValueError("缺少评分模型的 OpenAI 兼容配置")
    destination.mkdir(parents=True, exist_ok=False)
    (destination / "prepared.json").write_bytes((args.cache / "prepared.json").read_bytes())
    # The scoring adapter may have been finalized after the capture. Preserve
    # precisely what graded these receipts, even on an unpublished checkout.
    with ZipFile(destination / "grader.zip", "x", ZIP_DEFLATED) as bundle:
        for filename in ("prepare.py", "run.py", "score.py", "world.py"):
            bundle.write(Path(__file__).with_name(filename), filename)
    judge_env = "GAIA2_TIME_JUDGE_API_KEY"
    previous = os.environ.get(judge_env)
    os.environ[judge_env] = key
    results = {}
    try:
        for name, arm in record["arms"].items():
            if arm["status"] != "sealed" or not arm.get("eligible"):
                results[name] = {"status": "unavailable", "reason": "capture_unavailable" if
                                 arm["status"] != "sealed" else "agent_capture_ineligible"}
                continue
            results[name] = grade(args.cache.resolve(), source / name / "world",
                                  model=config["STRUCTURED_MODEL"], provider="openai",
                                  endpoint=config["STRUCTURED_BASE_URL"], api_key_env=judge_env,
                                  output=destination / name)
    finally:
        if previous is None:
            os.environ.pop(judge_env, None)
        else:
            os.environ[judge_env] = previous
    complete = all(results[name]["status"] in ("passed", "failed") and record["arms"][name].get("eligible")
                 for name in results)
    paired = complete and set(results) == set(ARMS)
    outcome = schedule_outcome(results, paired)
    write_json(destination / "comparison.json", {"case": CASE, "planned_pairs": int(set(results) == set(ARMS)), "scored_pairs": int(paired),
               "capture_sha256": checksum(source / "checksums.json"), "grader_sha256": checksum(destination / "grader.zip"),
               "upstream": upstream, "execution": {arm: observed_execution(source / arm, arm) for arm in results},
               "schedule_outcome": outcome, "arms": results})
    files = sorted(path for path in destination.rglob("*") if path.is_file())
    write_json(destination / "checksums.json", {path.relative_to(destination).as_posix(): checksum(path) for path in files})
    print(json.dumps({"arms": {name: result["status"] for name, result in results.items()},
                      "scored_pairs": int(paired), "schedule_outcome": outcome["status"]}, ensure_ascii=False))
    return complete


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("preflight", "capture", "grade"):
        child = sub.add_parser(command)
        child.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
        child.add_argument("--output", required=True, type=Path)
        child.add_argument("--model-env", type=Path, default=ROOT / ".env")
        if command != "grade":
            child.add_argument("--agent", choices=("both", *ARMS), default="both")
        if command == "grade":
            child.add_argument("--capture", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "grade":
        return 0 if score_pair(args) else 1
    return 0 if run_pair(args, preflight=args.command == "preflight") else 1


if __name__ == "__main__":
    sys.exit(main())
