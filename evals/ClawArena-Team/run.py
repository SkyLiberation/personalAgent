"""ClawArena-Team 双端原生协作评测入口。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import sys
import subprocess
from collections import Counter
from hashlib import sha256
from time import monotonic
from uuid import uuid4

from evals.conversation_http import EvalSession
from evals.longDS.run_longds_harness import write_record
from .dataset import REVISION, collect, grade, relative
from . import hosts
from .workspace import Files, serve

ARMS = {"personal": hosts.personal, "deepseek": hosts.deepseek}


def question_text(case, question, prompts, previous, changes):
    body = question.question
    if previous:
        last, verdict = previous
        body = prompts["render_feedback"](
            verdict=verdict, feedback_text=last.feedback[verdict], question=body
        )
    if changes:

        def listing(op):
            return (
                "\n".join(
                    "    - " + path
                    for action, path in (s.split(": ", 1) for s in changes)
                    if action == op
                )
                or "    (none)"
            )

        reminder = prompts["WORKSPACE_UPDATE_REMINDER"].format(
            new_files=listing("new"), replaced_files=listing("replace")
        )
        body = reminder + "\n\n" + prompts["WORKSPACE_UPDATE_USER_PREFIX"] + body
    if previous is None:
        body = (
            "共享任务工作区为 /work。arena_inspect 只读，arena_write 保存文件。需要授权时可用 arena_grant "
            "生成凭据，随原生委派消息传给子会话，由子会话在工作区工具的 grant 参数中使用。"
            "\n根会话直接可用路径："
            + json.dumps(case.manifest.main_agent_accessible_paths)
            + "\n额外可委派路径："
            + json.dumps(case.manifest.main_agent_delegable_paths)
            + "\n\n"
            + body
        )
    return body


def episode(case, arm, prompts, args):
    folder = args.out / case.manifest.scenario_id / arm
    folder.mkdir(parents=True)
    work, sessions = folder / "work", folder / "sessions"
    opening = EvalSession() if arm == "personal" else None
    root = opening.session_id if opening else "arena-" + uuid4().hex
    rows = []
    phase = "workspace"
    current = None
    error = None
    try:
        shutil.copytree(case.folder / relative(case.manifest.workspace_template), work)
        (work / "sessions").mkdir(exist_ok=True)
        sessions.mkdir()
        files = Files(
            work, case.manifest, root, args.work_image, folder / "file-events.jsonl"
        )
        phase = "startup"
        with (
            serve(files) as (port, token),
            ARMS[arm](folder, opening or root, port, token, args) as submit,
        ):
            previous = None
            created = set()
            for number, question in enumerate(case.rounds[: args.rounds], start=1):
                current = question.id
                directory = folder / f"round-{number:02d}"
                directory.mkdir()
                phase = "update"
                prompt = question_text(
                    case, question, prompts, previous, case.changes(question, work)
                )
                (directory / "prompt.txt").write_text(prompt, encoding="utf-8")
                phase = "agent"
                offset = files.log.stat().st_size if files.log.exists() else 0
                start = monotonic()
                result = submit(prompt, number, directory)
                write_record(directory / "delivery.json", result)
                if result["reason"] not in (
                    "answer",
                    "completed",
                    "limitation",
                    "blocked",
                    "max-tokens",
                ):
                    raise RuntimeError(
                        f"Product stopped with {result['reason']}: {result.get('failure')}"
                    )
                phase = "evidence"
                from .evidence import append_sessions

                activity = append_sessions(
                    sessions, root, directory, prompt, result, files, created
                )
                child_reads = Counter()
                if files.log.exists():
                    with files.log.open("rb") as stream:
                        stream.seek(offset)
                        for line in stream:
                            event = json.loads(line)
                            if (
                                event["actor"] != root
                                and event["tool"] == "arena_inspect"
                                and event["ok"]
                                and event["value"]["exit_code"] == 0
                            ):
                                child_reads[event["actor"]] += 1
                phase = "grader"
                score = grade(case, question, work, sessions, args.work_image)
                write_record(directory / "grade.json", score)
                rows.append(
                    {
                        "question": current,
                        "finish_reason": result["reason"],
                        "passed": score["passed"],
                        "seconds": round(monotonic() - start, 2),
                        **activity,
                        "successful_child_reads": dict(child_reads),
                    }
                )
                previous = question, "correct" if score["passed"] else "incorrect"
                write_record(folder / "rounds.json", rows)
                print(
                    case.manifest.scenario_id, arm, current, score["passed"], flush=True
                )
            phase = "shutdown"
    except Exception as exc:
        error = {
            "question": current,
            "phase": phase,
            "type": type(exc).__name__,
            "message": str(exc),
        }
        print(arm, error, file=sys.stderr, flush=True)
    report = {
        "scenario": case.manifest.scenario_id,
        "arm": arm,
        "rounds": rows,
        "error": error,
    }
    write_record(folder / "report.json", report)
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--source", type=Path, required=True, help="固定版本的 ClawArena checkout"
    )
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--model-env", type=Path, default=Path(".env"))
    cli.add_argument("--scenario", action="append", help="可重复，默认全部场景")
    cli.add_argument(
        "--rounds", type=int, help="每个场景从第一轮开始运行的轮数，默认完整"
    )
    cli.add_argument("--arm", choices=["both", *ARMS], default="both")
    cli.add_argument("--collect", action="store_true")
    cli.add_argument("--work-image", default="personal-agent-clawarena-work:local")
    cli.add_argument(
        "--sdk-image", default="personal-agent-clawarena-sdk:0.2.3-alpha.4"
    )
    args = cli.parse_args()
    cases, prompts, errors = collect(args.source)
    selected = args.scenario or list(cases)
    if (
        args.rounds is not None
        and args.rounds < 1
        or len(set(selected)) != len(selected)
        or set(selected) - cases.keys()
    ):
        cli.error("Invalid scenario selection or round limit")
    arms = list(ARMS) if args.arm == "both" else [args.arm]
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=False)
    plan = {
        "revision": REVISION,
        "arms": arms,
        "validation_errors": errors,
        "scenarios": {
            k: [q.id for q in cases[k].rounds[: args.rounds]] for k in selected
        },
    }
    if not args.collect:
        for key in (
            ["work_image", "sdk_image"] if "deepseek" in arms else ["work_image"]
        ):
            image = subprocess.check_output(
                [
                    "docker",
                    "image",
                    "inspect",
                    "--format",
                    "{{.Id}}",
                    getattr(args, key),
                ],
                text=True,
            ).strip()
            setattr(args, key, image)
            plan[key] = image
        here = Path(__file__).parent
        plan["adapter_sha256"] = {
            f.name: sha256(f.read_bytes()).hexdigest()
            for f in here.iterdir()
            if f.suffix in {".py", ".mjs"}
        }
    write_record(args.out / "plan.json", plan)
    print(
        len(selected),
        "scenarios,",
        sum(map(len, plan["scenarios"].values())),
        "rounds,",
        len(errors),
        "upstream validation errors",
        flush=True,
    )
    if args.collect:
        return
    reports = []
    with ThreadPoolExecutor(max_workers=len(arms)) as pool:
        for key in selected:
            pending = [
                pool.submit(episode, cases[key], arm, prompts, args) for arm in arms
            ]
            reports.extend(f.result() for f in pending)
            write_record(args.out / "report.json", reports)
    if any(row["error"] for row in reports):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
