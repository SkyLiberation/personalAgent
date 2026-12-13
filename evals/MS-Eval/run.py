"""Run and score the fixed MS-Eval arxiv-survey-presentation task."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
from importlib import import_module
from pathlib import Path
import re
import subprocess
from time import monotonic
from urllib.parse import urlsplit

from dotenv import dotenv_values

from evals.run_deepseek_harness import sha256
from evals.Toolathlon.runner import docker

from .agents import BUDGET, HARNESS_IMAGE, OUTPUT_TOKENS, TIMEOUT, Delivery, ModelSettings, deepseek, personal, write_json
from .runtime import CASE, IMAGE, gateway, mount, preflight, sandbox


SUITE_REVISION = "4c1bbd3dc0d736623bba563e56cfd8666f85daac"
GYM_REVISION = "872ebef73f170a565136d4521ddb02b41872362e"
ARMS = ("personal", "deepseek")
ARTIFACTS = ("Survey_Data.xlsx", "NLP_Survey.pptx")
archive = import_module("evals.BrowseComp-Plus.run")


def source(upstream: Path) -> tuple[Path, Path]:
    gym = upstream / "toolathlon_gym"
    for repo, expected in ((upstream, SUITE_REVISION), (gym, GYM_REVISION)):
        revision = subprocess.check_output(("git", "-C", str(repo), "rev-parse", "HEAD"), text=True).strip()
        diff = subprocess.check_output(("git", "-C", str(repo), "diff", "--name-only", "HEAD", "--", "."))
        if revision != expected or diff:
            raise ValueError(f"Expected pinned clean upstream {expected} in {repo}")
    return gym, gym / "tasks/finalpool" / CASE


def grade(scorer: Path, workspace: Path, out: Path, image: str) -> dict:
    result = subprocess.run(("docker", "run", "--rm", "--network", "none", "--mount", mount(scorer, "/grader.py"),
                             "--mount", mount(workspace, "/submission"), image, "/grader.py", "--agent_workspace",
                             "/submission"), capture_output=True, text=True, encoding="utf-8", timeout=90)
    (out / "official-grader.log").write_text(result.stdout + result.stderr, encoding="utf-8")
    counts = re.search(r"Passed: (\d+), Failed: (\d+)", result.stdout)
    if not counts or result.returncode not in (0, 1):
        return {"status": "grading_error", "exit_code": result.returncode}
    passed, failed = (int(count) for count in counts.groups())
    return {"status": "passed" if result.returncode == 0 else "failed", "exit_code": result.returncode,
            "passed_checks": passed, "failed_checks": failed}


def solve(args: argparse.Namespace, gym: Path, case: Path, model: ModelSettings | None, key: str | None, selected_arms: tuple[str, ...]) -> dict:
    captures: dict[str, Delivery] = {}
    out = args.output
    with ExitStack() as stack:
        environments = {}
        tool_catalog = None
        for arm in selected_arms:
            directory = out / arm
            directory.mkdir()
            name, workspace = stack.enter_context(sandbox(gym, case, directory, args.task_image))
            with gateway(name, workspace, directory / "preflight-gateway.log") as (config, catalog):
                preflight(name, workspace, config, catalog, directory)
                if tool_catalog is not None and catalog != tool_catalog:
                    raise ValueError("Task tool catalogs differ between arms")
                tool_catalog = catalog
            environments[arm] = name, workspace
            print(f"{arm}: tools and isolation preflight passed", flush=True)
        if args.preflight_only:
            return {"preflight_only": True, "verified_arms": list(environments)}
        if model is None or not key:
            raise ValueError("Expected model configuration for live execution")
        summaries = {}
        for arm, (name, workspace) in environments.items():
            directory = out / arm
            began = monotonic()
            print(f"{arm}: submitting {CASE}", flush=True)
            try:
                with gateway(name, workspace, directory / "gateway.log") as (config, catalog):
                    if catalog != tool_catalog:
                        raise ValueError("Live tool catalog differs from preflight")
                    if arm == "personal":
                        captures[arm] = personal(args.prompt, directory, config, args.model_env, model)
                    else:
                        captures[arm] = deepseek(args.prompt, directory, config, model, key, args.harness_image)
            except Exception as error:
                captures[arm] = Delivery(reason="runtime_error", error=str(error).replace(key, "[redacted]"))
            result = captures[arm]
            write_json(directory / "delivery.json", result.model_dump(mode="json"))
            summaries[arm] = {"delivery": result.model_dump(exclude={"answer"}), "seconds": round(monotonic() - began, 2),
                              "artifacts": {file: sha256(workspace / file) for file in ARTIFACTS
                                            if (workspace / file).is_file()}}
            print(f"{arm}: {result.reason} ({result.model_steps} model steps)", flush=True)
    for arm, summary in summaries.items():
        result = captures[arm]
        if result.model_steps or summary["artifacts"]:
            summary["official_grader"] = grade(case / "evaluation/main.py", out / arm / "workspace", out / arm,
                                              args.task_image)
        else:
            summary["official_grader"] = {"status": "not_run"}
    complete = all(
        row["delivery"]["aligned_tools"] and row["official_grader"]["status"] in {"passed", "failed"}
        for row in summaries.values()
    )
    return {"arms": summaries, "complete": complete, "valid_artifact_pair": complete and selected_arms == ARMS}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, required=True)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--collect", action="store_true")
    modes.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--model-env", type=Path, default=Path(".env"))
    parser.add_argument("--task-image", default=IMAGE)
    parser.add_argument("--harness-image", default=HARNESS_IMAGE)
    parser.add_argument("--agent", choices=("both", *ARMS), default="both")
    args = parser.parse_args()
    selected_arms = ARMS if args.agent == "both" else (args.agent,)
    gym, case = source(args.upstream.resolve())
    scorer, prompt_path = case / "evaluation/main.py", case / "docs/task.md"
    inputs = {"case": CASE, "ms_eval_revision": SUITE_REVISION, "gym_revision": GYM_REVISION,
              "prompt_sha256": sha256(prompt_path), "scorer_sha256": sha256(scorer)}
    if args.collect:
        print(inputs)
        return 0
    if args.output is None:
        parser.error("--output is required for a fresh run")
    args.output = args.output.resolve()
    args.model_env = args.model_env.resolve()
    args.prompt = prompt_path.read_bytes().decode("utf-8")
    model = None
    key = None
    if not args.preflight_only:
        values = dotenv_values(args.model_env)
        model = ModelSettings.from_env(values)
        key = values.get("STRUCTURED_API_KEY")
        if not key:
            parser.error("Expected STRUCTURED_API_KEY in --model-env")
    args.output.mkdir(parents=True)
    (args.output / "question.txt").write_bytes(prompt_path.read_bytes())
    write_json(args.output / "plan.json", {**inputs, "code": archive.code_identity(),
                "planned_arms": selected_arms, "trials_per_arm": 1, "budget": BUDGET.model_dump(), "tool_concurrency": 1,
                "output_tokens": OUTPUT_TOKENS, "timeout_seconds": TIMEOUT,
                "model": model.model if model else None, "provider_host": urlsplit(model.base_url).hostname if model else None,
                "task_image": docker("image", "inspect", "--format", "{{.Id}}", args.task_image),
                "harness_image": args.harness_image})
    try:
        report = solve(args, gym, case, model, key, selected_arms)
    except Exception as error:
        write_json(args.output / "report.json", {"status": "error", "type": type(error).__name__, "error": str(error)})
        raise
    else:
        write_json(args.output / "report.json", report)
        return int(not args.preflight_only and not report["complete"])
    finally:
        archive.seal(args.output)


if __name__ == "__main__":
    raise SystemExit(main())
