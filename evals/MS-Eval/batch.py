"""Schedule independent sessions over the pinned MS-Eval sample."""

from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from dataclasses import dataclass
from importlib import import_module
import json
import os
from pathlib import Path
from time import monotonic, time
from urllib.parse import urlsplit

from dotenv import dotenv_values

from personal_agent.kernel.config_models import InteractionLoopConfig, Profile
from evals.run_deepseek_harness import sha256
from evals.Toolathlon.runner import docker
from evals.longDS.run_longds_harness import write_record
from .agents import (
    DEFERRED, DSH_TIMEOUT_SECONDS, OUTPUT_TOKENS, PERSONAL_TIMEOUT_SECONDS, RUN_BUDGET,
    ModelSettings, deepseek, personal, personal_profile,
)
from .deepagents_adapter import DEEPAGENTS_TIMEOUT_SECONDS, PACKAGES, run_graph
from .gym import commands, environment, sample
from .presets import NODE_API, ROSTER, SPILL_INLINE_TOKENS, SUBCALL_CONCURRENCY, roles
from .runtime import gateway


archive = import_module("evals.BrowseComp-Plus.run")


@dataclass(frozen=True)
class Batch:
    gym: Path
    output: Path
    env: Path
    task_image: str
    agent: str
    agent_image: str | None
    preflight: bool
    profile: Profile | None
    deepagents_python: Path | None
    cohort: str


def inputs(gym: Path, name: str, cohort: str, agent: str) -> dict:
    case = gym / "tasks/finalpool" / name
    return {"id": name, "servers": list(commands(gym, case, cohort, native=agent != "deepagents")),
            "prompt": sha256(case / "docs/task.md"), "grader": sha256(case / "evaluation/main.py"),
            "preprocess": sha256(case / "preprocess/main.py"), "config": sha256(case / "task_config.json")}


def episode(batch: Batch, item: dict) -> dict:
    name = item["id"]
    out = batch.output / name
    out.mkdir()
    for key in ("PERSONAL_AGENT_E2E_TRACE_DIR", "PERSONAL_AGENT_PRODUCT_EVIDENCE_DIR"):
        os.environ[key] = str(out / key.lower())
    row = {"id": name, "started": time(), "stage": "prepare", "score": None}
    print(f"Starting {name}", flush=True)
    secret = ""
    try:
        if inputs(batch.gym, name, batch.cohort, batch.agent) != item:
            raise ValueError("MS-Eval inputs changed since collection")
        env = dotenv_values(batch.env)
        model = ModelSettings.from_env(env)
        secret = env.get("STRUCTURED_API_KEY")
        if not secret:
            raise ValueError("Missing model API key")
        case = batch.gym / "tasks/finalpool" / name
        prompt = (case / "docs/task.md").read_bytes()
        (out / "question.txt").write_bytes(prompt)
        with environment(batch.gym, case, out, batch.task_image, batch.cohort,
                         native_image=batch.agent_image) as (tools, workspace, grade):
            row["stage"] = "gateway"
            with gateway(tools, out / "gateway.log", out / "services.json") as (cfg, catalog):
                names = [t.remote_name for t in cfg.tools]
                if {n.split("__", 1)[0] for n in names} != set(item["servers"]):
                    raise ValueError("Missing task service")
                question = None if batch.preflight else prompt.decode("utf-8")
                started = monotonic()
                if batch.agent != "deepagents" and (workspace is None or not batch.agent_image):
                    raise RuntimeError("Native tools require a shared task volume and Linux image")
                if batch.profile is not None:
                    row["stage"] = "web"
                    write_record(out / "inventory.json", {"tools": catalog})
                    result = personal(question, out, cfg, batch.env, model, batch.profile,
                                      image=batch.agent_image, volume=workspace.volume)
                elif batch.agent == "deepagents":
                    row["stage"] = "deepagents"
                    write_record(out / "inventory.json", {"tools": catalog})
                    result = run_graph(batch.deepagents_python, out, cfg, question, model, secret)
                else:
                    row["stage"] = "sdk"
                    roster = roles(batch.gym, cfg.server_id, names)
                    write_record(out / "inventory.json", {"tools": catalog, "roles": {r.name: r.tools for r in roster}})
                    result = deepseek(question, out, cfg, model, secret, batch.agent_image, roster,
                                      workspace_mount=workspace.mount)
                row["seconds"] = round(monotonic() - started, 2)
            if result is not None:
                write_record(out / "delivery.json", result.model_dump(mode="json"))
                row["delivery"] = result.model_dump(exclude={"answer"})
                row["stage"] = "grader"
                row["grader"] = grade()
                if row["grader"]["status"] == "error":
                    raise RuntimeError("Grader error, see evaluation.log")
                row["score"] = int(row["grader"]["status"] == "passed")
                row["submitted"] = bool(result.reason == ("answer" if batch.agent == "personal" else "completed") and result.answer.strip())
                if result.reason in {"error", "runtime_error", "no_terminal", "failed"}:
                    raise RuntimeError(f"{batch.agent} stopped with {result.reason}")
                if result.error or not result.aligned_tools:
                    raise RuntimeError(result.error or "Model declarations differ from task configuration")
        row["stage"] = "finished"
    except Exception as error:
        text = str(error)
        row["error"] = {"type": type(error).__name__, "detail": text.replace(secret, "[redacted]") if secret else text}
    row["ended"] = time()
    write_record(out / "report.json", row)
    archive.seal(out)
    return row


def schedule(batch: Batch, tasks: list[dict], jobs: int) -> list[dict]:
    remaining = iter(tasks)
    rows = []
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        pending = {}
        paused = False
        while True:
            while not paused and len(pending) < jobs and (item := next(remaining, None)):
                pending[pool.submit(episode, batch, item)] = item
            if not pending:
                break
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                pending.pop(future)
                row = future.result()
                rows.append(row)
                trace = batch.output / row["id"] / "turn-trace.json"
                if "error" in row and batch.agent == "personal" and trace.is_file():
                    failure = json.loads(trace.read_bytes()).get("failure") or {}
                    if failure.get("reason_code") == "provider_quota_exhausted":
                        paused = True
                print(f"{len(rows)}/{len(tasks)} {row['id']} {row['stage']} score={row['score']} {row.get('error', '')}", flush=True)
            if len(rows) >= jobs and all("error" in r for r in rows[-jobs:]):
                paused = True
            write_record(batch.output / "report.json", {"planned": len(tasks), "paused": paused, "rows": rows})
    return rows


def run(args, gym: Path, versions: dict) -> int:
    chosen = sample(gym, args.cohort)
    if args.case:
        if not set(args.case) <= set(chosen) or len(set(args.case)) != len(args.case):
            raise ValueError("Only unique IDs from --collect are accepted")
        chosen = args.case
    tasks = [inputs(gym, name, args.cohort, args.agent) for name in chosen]
    personal_run = args.agent == "personal"
    selected = personal_profile(no_budget=args.no_budget) if personal_run else None
    limited = args.agent == "deepagents" or (selected is not None and "budget" in selected.plugins)
    profile = ({"profile": selected.model_dump(), "deferred": DEFERRED.model_dump(mode="json"),
                "max_agent_calls": InteractionLoopConfig().max_agent_calls if limited else None,
                "tool_concurrency": 1}
               if selected is not None else {
                   "presets": ROSTER, "tool_mode": "ptc", "spill_inline_tokens": SPILL_INLINE_TOKENS,
                   "subcall_concurrency": SUBCALL_CONCURRENCY, "node_api": NODE_API,
               })
    timeout = PERSONAL_TIMEOUT_SECONDS if personal_run else DSH_TIMEOUT_SECONDS
    if args.agent == "deepagents":
        timeout = DEEPAGENTS_TIMEOUT_SECONDS
        profile = {"packages": PACKAGES, "max_concurrency": 2}
    if args.collect:
        print(json.dumps({"cohort": args.cohort, "count": len(tasks), "tasks": chosen, **profile}, indent=2))
        return 0
    if args.output is None:
        raise ValueError("Select a fresh --output")
    model_env = args.model_env.resolve()
    model = ModelSettings.from_env(dotenv_values(model_env))
    output = args.output.resolve()
    output.mkdir(parents=True)
    def image_id(tag):
        return docker("image", "inspect", "--format", "{{.Id}}", tag)
    batch = Batch(gym, output, model_env, image_id(args.task_image), args.agent,
                  image_id(args.agent_image) if args.agent != "deepagents" else None, args.preflight_only, selected,
                  args.deepagents_python.resolve() if args.deepagents_python else None, args.cohort)
    write_record(output / "plan.json", {**versions, "cohort": args.cohort, "code": archive.code_identity(), "tasks": tasks,
                 "agent": args.agent, "jobs": args.jobs, "output_tokens": OUTPUT_TOKENS if args.agent == "deepagents" else None,
                 "trials": 1, "preflight_only": args.preflight_only, **profile,
                 "budget": RUN_BUDGET.model_dump() if limited else None, "timeout": timeout, "task_image": batch.task_image,
                 "agent_image": batch.agent_image, "model": model.model, "host": urlsplit(model.base_url).hostname})
    rows = schedule(batch, tasks, args.jobs)
    archive.seal(output)
    return int(len(rows) != len(tasks) or any("error" in r for r in rows))

