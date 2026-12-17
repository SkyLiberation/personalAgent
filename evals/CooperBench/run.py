"""以同一入口收集或运行 CooperBench 功能组。"""

import argparse
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from time import monotonic

from evals.longDS.run_longds_harness import write_record
from evals.SwarmBench.run import HARNESS
from .dataset import Case, REVISION, catalog
from .harness import run_team
from .profile import limits
from .workspace import shell_endpoint, workspace

HERE = Path(__file__).resolve().parent


def episode(case: Case, args):
    out = args.out / case.key.replace(",", "-")
    out.mkdir(parents=True)
    write_record(out / "case.json", asdict(case))
    team = args.agent != "deepseek-subagent"
    prompt = case.prompt(args.source, team=team)
    (out / "prompt.txt").write_text(prompt, encoding="utf-8")
    started = monotonic()
    phase = "workspace"
    result = {"case": case.key, "passed": None}
    try:
        with workspace(case.image) as work:
            write_record(out / "workspace.json", {"task_image": work.image, "base_commit": work.commit,
                                                 "base_tree": work.tree, "network": "none"})
            phase = args.agent
            def seal(delivery):
                tree = work.patch(out / "candidate.patch")
                write_record(out / "delivery.json", delivery)
                write_record(out / "sealed-tree.json", {"tree": tree, "base_tree": work.tree})
                result["finish_reason"] = delivery["finish_reason"]

            with shell_endpoint(work) as (url, token):
                try:
                    if args.agent == "personal":
                        from .personal import run_personal
                        run_personal(out, prompt, args.model_env, url, token, seal)
                    else:
                        run_team(out, prompt, args.sdk_image, args.model_env, url, token, seal,
                                 harness=args.harness_source, team=team)
                except Exception as exc:
                    if "finish_reason" not in result:
                        raise
                    result["host_error_after_seal"] = {"type": type(exc).__name__, "message": str(exc)}
        phase = "grade"
        process = subprocess.run([args.grader_python, "-X", "utf8", HERE / "grade.py", args.source, out],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        (out / "grader.log").write_bytes(process.stdout)
        process.check_returncode()
        scores = json.loads((out / "grade.json").read_bytes())
        result["passed"] = all(scores[str(feature)]["passed"] for feature in case.features)
        result["features_passed"] = sum(scores[str(f)]["passed"] for f in case.features)
        team = json.loads((out / "team.json").read_bytes())
        result["children"] = len(team["children"])
        result["board_tasks"] = len(team["final_tasks"])
    except Exception as exc:
        result["error"] = {"phase": phase, "type": type(exc).__name__, "message": str(exc)}
        if isinstance(exc, subprocess.CalledProcessError) and exc.stderr:
            result["error"]["detail"] = exc.stderr.decode(errors="replace")[-2500:]
    result["seconds"] = round(monotonic() - started, 2)
    checksums = {p.name: sha256(p.read_bytes()).hexdigest() for p in out.iterdir() if p.is_file()}
    write_record(out / "checksums.json", checksums)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", choices=("personal", "deepseek", "deepseek-subagent"), default="deepseek")
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--case", action="append", help="repo/task/feature,feature，可重复")
    parser.add_argument("--subset", default="all")
    parser.add_argument("--collect", action="store_true")
    parser.add_argument("--model-env", type=Path, default=Path(".env"))
    parser.add_argument("--harness-source", type=Path, default=HARNESS, help="固定版本的 DSH 源码目录")
    parser.add_argument("--sdk-image", default="personal-agent-clawarena-sdk:0.2.3-alpha.4")
    parser.add_argument("--grader-python", type=Path, default=Path(sys.executable))
    args = parser.parse_args()
    args.source = args.source.resolve(strict=True)
    args.out = args.out.resolve()
    cases = catalog(args.source, args.subset)
    if args.case:
        selected = {case.key: case for case in cases}
        if len(set(args.case)) != len(args.case) or set(args.case) - selected.keys():
            parser.error("用例重复或不在指定的上游子集中")
        cases = [selected[key] for key in args.case]
    args.out.mkdir(parents=True, exist_ok=False)
    write_record(args.out / "plan.json", {
        "revision": REVISION, "subset": args.subset, "cases": [case.key for case in cases],
        "agent": args.agent, "team": args.agent != "deepseek-subagent",
        "limits": limits(personal=args.agent == "personal"),
        "adapter_sha256": {p.name: sha256(p.read_bytes()).hexdigest() for p in HERE.iterdir()
                           if p.suffix in {".py", ".mjs"}},
    })
    print(f"{len(cases)} cases", flush=True)
    if args.collect:
        return
    reports = []
    for case in cases:
        report = episode(case, args)
        reports.append(report)
        write_record(args.out / "report.json", reports)
        print(json.dumps(report, ensure_ascii=False), flush=True)
    if any("error" in report or "host_error_after_seal" in report for report in reports):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
