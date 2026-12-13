"""Run paired dual-control Telecom tasks with the official simulator and scorer."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import random
import subprocess
from time import monotonic
from typing import Literal, NotRequired, TypedDict

from dotenv import dotenv_values
from loguru import logger

from evals.DynaRev.run import archive, code_identity
from evals.longDS.run_longds_harness import write_record
from evals.mcp_harness_profile import ModelSettings, OUTPUT_LIMIT
from evals.run_deepseek_harness import CHECKOUT
from .agents import BUDGET, HARNESS_IMAGE, TIMEOUT, deepseek, personal


REVISION = "5ba9e3e56db57c5e4114bf7f901291f09b2c5619"
DEFAULT_CASES = (0, 38, 69)
ARMS = ("personal", "deepseek")


class ArmResult(TypedDict):
    status: Literal["captured", "scored", "invalid", "grading_error"]
    seconds: float
    termination: NotRequired[str]
    steps: NotRequired[int]
    reward: NotRequired[float]
    passed: NotRequired[bool]
    error_type: NotRequired[str]
    error: NotRequired[str]


class PairResult(TypedDict):
    task_id: str
    arms: dict[str, ArmResult]
    valid_pair: bool
    setup_error: NotRequired[str]


def source(checkout: Path):
    for args, expected in [(("rev-parse", "HEAD"), REVISION), (("status", "--porcelain", "--", "src", "data"), "")]:
        actual = subprocess.check_output(("git", "-C", str(checkout), *args), text=True).strip()
        if actual != expected:
            raise ValueError(f"Expected clean Telecom v0.1.3 checkout at {checkout}")
    os.environ["TAU2_DATA_DIR"] = str(checkout / "data")
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    from tau2.domains.telecom import environment
    from tau2.utils import DATA_DIR

    if (not Path(environment.__file__).resolve().is_relative_to(checkout / "src")
            or DATA_DIR.resolve() != checkout / "data"):
        raise ValueError("Install the pinned upstream checkout in editable mode")
    return environment.get_tasks()


def dual_control(task):
    actions = task.evaluation_criteria.actions if task.evaluation_criteria else ()
    return {a.requestor for a in actions or ()} == {"assistant", "user"}


def simulate(arm, task, env, agent, config, out, model_env, model, key, harness_image, seed) -> ArmResult:
    from tau2.config import DEFAULT_MAX_ERRORS, DEFAULT_MAX_STEPS
    from tau2.orchestrator.orchestrator import Orchestrator
    from tau2.user.user_simulator import UserSimulator

    user = UserSimulator(tools=env.get_user_tools(), instructions=str(task.user_scenario),
                         llm="openai/" + model.model, llm_args={"api_base": model.base_url, "api_key": key,
                         "temperature": 0, "timeout": 120, "num_retries": 1})
    orchestrator = Orchestrator(domain="telecom", task=task, agent=agent, user=user, environment=env,
                                max_steps=DEFAULT_MAX_STEPS, max_errors=DEFAULT_MAX_ERRORS, seed=seed)
    began = monotonic()
    try:
        runner = (personal(out, config, model_env, model) if arm == "personal"
                  else deepseek(out, config, model, key, harness_image))
        with runner as agent.reply:
            sim = orchestrator.run()
            sim.trial = 0
            write_record(out / "simulation.json", sim.model_dump(mode="json"))
        return {"status": "captured", "seconds": round(monotonic() - began, 2),
                "termination": sim.termination_reason.value, "steps": orchestrator.step_count}
    except Exception as exc:
        write_record(out / "partial-trajectory.json", [m.model_dump(mode="json") for m in orchestrator.trajectory])
        return {"status": "invalid", "seconds": round(monotonic() - began, 2), "error_type": type(exc).__name__,
                "error": str(exc).replace(key, "[redacted]")}
    finally:
        agent.close()


def run_task(task, directory, model_env, model, key, image, seed, selected_arms) -> PairResult:
    from tau2.data_model.simulation import SimulationRun
    from tau2.domains.telecom.environment import get_environment
    from tau2.domains.telecom.utils import TELECOM_MAIN_POLICY_PATH
    from tau2.evaluator.evaluator import EvaluationType, evaluate_simulation
    from .bridge import SessionAgent
    from .gateway import serve

    with ExitStack() as stack:
        environments = {}
        initial = []
        for arm in selected_arms:
            out = directory / arm
            out.mkdir(parents=True)
            env = get_environment()
            agent = SessionAgent(TELECOM_MAIN_POLICY_PATH.read_text(encoding="utf-8"))
            config = stack.enter_context(serve(env, agent))
            initial.append({"agent_db": env.get_db_hash(), "user_db": env.get_user_db_hash(),
                            "policy_sha256": sha256(env.get_policy().encode()).hexdigest(),
                            "agent_tools": [t.openai_schema for t in env.get_tools()],
                            "user_tools": [t.openai_schema for t in env.get_user_tools()]})
            environments[arm] = (env, agent, config)
        if any(item != initial[0] for item in initial[1:]):
            raise ValueError("Initial databases, policy or tool schemas differ between arms")
        write_record(directory / "environment.json", initial[0])
        with ThreadPoolExecutor(max_workers=2) as pool:
            runs = {arm: pool.submit(simulate, arm, task, *environments[arm], directory / arm, model_env,
                                     model, key, image, seed) for arm in selected_arms}
            results = {arm: run.result() for arm, run in runs.items()}
    for arm, row in results.items():
        if row["status"] != "captured":
            continue
        out = directory / arm
        try:
            sim = SimulationRun.model_validate_json((out / "simulation.json").read_bytes())
            reward = evaluate_simulation(sim, task, EvaluationType.ALL, solo_mode=False, domain="telecom")
            write_record(out / "official-reward.json", reward.model_dump(mode="json"))
            row.update(status="scored", reward=reward.reward, passed=reward.reward == 1)
        except Exception as exc:
            row.update(status="grading_error", error_type=type(exc).__name__, error=str(exc))
    return {"task_id": task.id, "arms": results, "valid_pair": selected_arms == ARMS and all(r["status"] == "scored" for r in results.values())}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--collect", action="store_true")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--case", type=int, action="append", help="以 0 为起点的标准集索引，可重复指定")
    selection.add_argument("--all-dual-control", action="store_true", help="选择全部有客服和用户两类参考动作的题目")
    parser.add_argument("--model-env", type=Path, default=Path(".env"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--harness-image", default=HARNESS_IMAGE)
    parser.add_argument("--agent", choices=("both", *ARMS), default="both")
    args = parser.parse_args()
    selected_arms = ARMS if args.agent == "both" else (args.agent,)
    logger.remove()
    tasks = source(args.upstream.resolve())
    indices = ([i for i, task in enumerate(tasks) if dual_control(task)]
               if args.all_dual_control else args.case or DEFAULT_CASES)
    if len(set(indices)) != len(indices) or any(i < 0 or i >= len(tasks) for i in indices):
        parser.error("任务索引越界或重复")
    if args.collect:
        print(json.dumps({"total": len(tasks), "dual_control": sum(map(dual_control, tasks)), "selected": indices,
                          "tasks": [{"index": i, "id": t.id, "dual_control": dual_control(t)} for i, t in enumerate(tasks)]},
                         ensure_ascii=False))
        return 0
    if args.output is None:
        parser.error("必须为每次运行指定新的 --output")
    out = args.output.resolve()
    model_env = args.model_env.resolve()
    values = dotenv_values(model_env)
    model = ModelSettings.from_env(values)
    key = values.get("STRUCTURED_API_KEY")
    if not key:
        parser.error("模型配置缺少 STRUCTURED_API_KEY")
    seed = random.Random(300).randint(0, 1_000_000)
    out.mkdir(parents=True, exist_ok=False)
    write_record(out / "plan.json", {"tau2_revision": REVISION, "model": model.model_dump(), "code": code_identity(),
                 "harness_image": args.harness_image, "sdk_revision": subprocess.check_output(
                     ("git", "-C", str(CHECKOUT), "rev-parse", "HEAD"), text=True).strip() if "deepseek" in selected_arms else None,
                 "packages": {name: version(name) for name in ("litellm", "mcp", "openai", "tau2", "pydantic")},
                 "planned": {i: tasks[i].id for i in indices}, "arms": selected_arms, "trials": 1, "simulator_seed": seed,
                 "user_llm": "openai/" + model.model, "user_temperature": 0, "budget_per_turn": BUDGET.model_dump(),
                 "output_limit": OUTPUT_LIMIT, "timeout": TIMEOUT, "upstream_max_steps": 200, "upstream_max_errors": 10})
    results: dict[int, PairResult] = {}
    try:
        for i in indices:
            print(f"开始 Telecom {i} 验证", flush=True)
            try:
                results[i] = run_task(tasks[i], out / f"case-{i:03}", model_env, model, key, args.harness_image, seed, selected_arms)
            except Exception as exc:
                results[i] = {"task_id": tasks[i].id, "arms": {}, "valid_pair": False,
                              "setup_error": f"{type(exc).__name__}: {exc}".replace(key, "[redacted]")}
            write_record(out / "report.json", results)
            print(json.dumps(results[i], ensure_ascii=False), flush=True)
            if not all(results[i]["arms"].get(arm, {}).get("status") == "scored" for arm in selected_arms):
                return 2
        return 0
    finally:
        archive(out)


if __name__ == "__main__":
    raise SystemExit(main())
