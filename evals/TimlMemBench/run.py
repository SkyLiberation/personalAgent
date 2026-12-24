"""Collect, check or run the TimlMemBench Chinese DSH + Mem0 evaluation."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO
from uuid import uuid4

from dotenv import dotenv_values
from pydantic import BaseModel

from evals.mcp_harness_profile import ModelSettings
from evals.run_deepseek_harness import sha256

from .benchmark import BASELINE, DEFAULT_IDS, REVISION, Benchmark, Scenario, seal
from .harness import DSH_REV, MODEL_KEY_ENV, VERSIONS, Runtime, launch

ROOT = Path(__file__).resolve().parents[2]
TEMP = ROOT / ".tmp"
LOCAL_NODE = TEMP / "timl-bin/node_modules/node-win-x64/bin/node.exe"
MODEL = ModelSettings(
    model="MiniMax-M3.1-Flash",
    base_url="https://api.minimax.cn/v1",
    context_window=1_000_000,
)


class Score(BaseModel):
    task_id: str
    judge_parse_ok: bool
    judge_correct: bool | None


def grade(bench: Benchmark, output: Path, ids: list[str]) -> None:
    scores = output / "scores.jsonl"
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-X",
            "utf8",
            str(bench.code / "score_baseline_predictions.py"),
            "--predictions",
            str(output / "predictions.jsonl"),
            "--output",
            str(scores),
            "--base-url",
            MODEL.base_url,
            "--model",
            MODEL.model,
            "--api-key-env",
            MODEL_KEY_ENV,
            "--judge-retries",
            "0",
        ],
        env={k: v for k, v in os.environ.items() if k != "MEM0_API_KEY"},
        check=True,
    )
    records = [
        Score.model_validate_json(line)
        for line in scores.read_text(encoding="utf-8").splitlines()
    ]
    if [s.task_id for s in records] != ids or any(
        not s.judge_parse_ok or s.judge_correct is None for s in records
    ):
        raise ValueError("评分缺失、顺序不符或解析失败，保留原始评分")
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-X",
            "utf8",
            str(bench.code / "aggregate_scores.py"),
            "--scores",
            str(scores),
            "--output-json",
            str(output / "metrics.json"),
            "--output-md",
            str(output / "metrics.md"),
        ],
        check=True,
    )
    print(
        f"有效评分 {len(records)}，逐题通过 {sum(s.judge_correct is True for s in records)}"
    )


def answer_group(
    bench: Benchmark,
    group: Scenario,
    runtime: Runtime,
    folder: Path,
    user: str,
    predictions: TextIO,
    *,
    check: bool,
) -> None:
    with launch(
        runtime, folder / "questions", user, capture=False, check=check
    ) as host:
        if not check:
            for question in group.questions:
                print(question.task_id, flush=True)
                answer, elapsed = host.turn(question.task_id, question.prompt())
                bench.predict(predictions, question, answer, elapsed)


def execute(
    bench: Benchmark, groups: list[Scenario], runtime: Runtime, out: Path, check: bool
) -> None:
    with (out / "predictions.jsonl").open("x", encoding="utf-8") as predictions:
        for group in groups:
            user = f"timl-{uuid4().hex}"
            folder = out / group.sample_id
            with launch(
                runtime, folder / "history", user, capture=True, check=check
            ) as host:
                if not check:
                    for index, transcript in enumerate(group.history, 1):
                        print(group.sample_id, "历史", index, flush=True)
                        host.turn(
                            f"session-{index}",
                            "请接收以下历史对话记录，仅确认收到。\n" + transcript,
                        )
            answer_group(bench, group, runtime, folder, user, predictions, check=check)
            if check:
                print("DSH 写入和问答配置已启动，未调用模型或 Mem0 平台")
                return


def run(args: argparse.Namespace, out: Path) -> None:
    bench = Benchmark(args.source)
    groups = bench.select(tuple(args.case or DEFAULT_IDS))
    questions = [q for group in groups for q in group.questions]
    history_count = sum(len(group.history) for group in groups)
    print(
        f"中文 962 例，已选 {len(questions)} 题，{len(groups)} 组共 {history_count} 个历史会话"
    )
    for q in questions:
        print(q.task_id, q.query)
    source = Path(__file__).resolve().parent
    snapshot = out / "source"
    sources = {}
    for path in (
        *source.glob("*.py"),
        source / "package.json",
        source / "audit.mjs",
        source.parent / "mcp_harness_profile.py",
        source.parent / "run_deepseek_harness.py",
        source.parent / "deepseek_runtime.py",
        source.parent / "BrowseComp-Plus/harness-budget.mjs",
    ):
        relative = path.relative_to(ROOT)
        target = snapshot / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        sources[relative.as_posix()] = sha256(target)
    plan = {
        "action": args.action,
        "baseline": BASELINE,
        "dataset": REVISION,
        "dsh_sdk": DSH_REV,
        "versions": VERSIONS,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "revision": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True
        ).strip(),
        "sources": sources,
        "history_count": history_count,
        "questions": [q.model_dump() for q in questions],
    }
    (out / "plan.json").write_text(
        json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if args.action == "collect":
        return
    runtime = Runtime(
        args.node.resolve(),
        args.runtime.resolve() / "node_modules",
        MODEL,
    )
    identity = {
        "digests": runtime.verify(),
        "provider": runtime.model.model_dump(),
        "judge": MODEL.model,
        "judge_url": MODEL.base_url,
        "model_key_env": MODEL_KEY_ENV,
    }
    shutil.copyfile(
        runtime.modules.parent / "package-lock.json", out / "package-lock.json"
    )
    (out / "runtime.json").write_text(json.dumps(identity, indent=2), encoding="utf-8")
    # Only the parent gateway needs the platform key, never the SDK subprocess.
    memory_key = os.environ.pop("MEM0_API", None)
    if args.action == "run":
        if memory_key is not None:
            os.environ["MEM0_API_KEY"] = memory_key
        elif "MEM0_API_KEY" not in os.environ:
            key = dotenv_values(ROOT / ".env").get("MEM0_API_KEY")
            if key:
                os.environ["MEM0_API_KEY"] = key
        missing = [
            name
            for name in (MODEL_KEY_ENV, "MEM0_API_KEY")
            if not os.environ.get(name, "").strip()
        ]
        if missing:
            raise ValueError(
                "缺少配置 "
                + ", ".join(missing).replace("MEM0_API_KEY", "MEM0_API 或 MEM0_API_KEY")
            )
    execute(bench, groups, runtime, out, args.action == "check")
    if args.action == "run":
        grade(bench, out, [q.task_id for q in questions])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("collect", "check", "run"))
    parser.add_argument("--source", type=Path, default=TEMP / "timl-src")
    parser.add_argument("--runtime", type=Path, default=TEMP / "timl-host")
    parser.add_argument(
        "--node",
        type=Path,
        default=LOCAL_NODE
        if LOCAL_NODE.exists()
        else Path(shutil.which("node") or "node"),
    )
    parser.add_argument(
        "--case", action="append", help="完整中文用例 ID，可重复；默认固定十题"
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    if not out.is_relative_to(TEMP.resolve()):
        parser.error("输出必须在仓库 .tmp 下")
    out.mkdir(parents=True, exist_ok=False)
    try:
        run(args, out)
    except Exception as error:
        message = str(error)
        for name, value in os.environ.items():
            if value and ("KEY" in name or name.startswith(MODEL_KEY_ENV)):
                message = message.replace(value, "[REDACTED]")
        failure = {"type": type(error).__name__, "message": message[:3000]}
        (out / "failure.json").write_text(
            json.dumps(failure, ensure_ascii=False), encoding="utf-8"
        )
        print(failure, file=sys.stderr)
        return 1
    finally:
        seal(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
