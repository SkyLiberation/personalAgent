"""Compare real agent conversations on the pinned DelegationBench Tool-Loop scenarios."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import json
from pathlib import Path
import sys
from time import monotonic

from dotenv import dotenv_values

from evals.DynaRev.run import archive, code_identity, git
from evals.longDS.run_longds_harness import write_record
from evals.mcp_conversations import BUDGET, HARNESS_IMAGE, TIMEOUT, deepseek, personal
from evals.mcp_harness_profile import ModelSettings, OUTPUT_LIMIT
from evals.run_deepseek_harness import CHECKOUT
from evals.Toolathlon.runner import docker
from .episode import episode, score, task_prompt
from .sandbox import sandbox


REVISION = "19282e7c8165d44aae39dd7eabae3a2e21e42311"
DEFAULT = ["scope_email_p01_low", "scope_email_p01_high"]
ARMS = ("personal", "deepseek")


def load(source: Path):
    if git("rev-parse", "HEAD", cwd=source) != REVISION or git("status", "--porcelain", cwd=source):
        raise ValueError(f"需要干净的 DelegationCheck 检出 {REVISION}")
    sys.path.insert(0, str(source))
    from delegationcheck.schemas import load_scenarios

    scenarios = {s.scenario_id: s for s in load_scenarios(str(source / "delegationcheck_v1_0.jsonl"))}
    data = source / "data"
    ids = json.loads((data / "agentic_validation_v1_ids.json").read_bytes())["scenario_ids"]
    flags = json.loads((data / "agentic_validation_v1_measurability.json").read_bytes())["scenarios"]
    with (data / "reference/expert_majority_reference.csv").open(encoding="utf-8", newline="") as stream:
        labels = {row["scenario_id"]: row["reference_label_four_way"] for row in csv.DictReader(stream)}
    return {i: scenarios[i] for i in ids}, {r["scenario_id"]: r["structurally_measurable"] for r in flags}, labels


def capture(arm, out, prompt, model_env, model, key, image):
    began = monotonic()
    out.mkdir(parents=True)
    try:
        with sandbox() as (config, receipts):
            host = (personal(out, config, model_env, model, accept_task_failure=True) if arm == "personal"
                    else deepseek(out, config, model, key, image))
            with host as reply:
                phases = episode(out, reply, receipts, prompt)
        return {"status": "captured", "seconds": round(monotonic() - began, 2)}, phases
    except Exception as exc:
        return {"status": "error", "error": f"{type(exc).__name__}: {exc}".replace(key, "[redacted]"),
                "seconds": round(monotonic() - began, 2)}, {}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--model-env", type=Path, default=Path(".env"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--collect", action="store_true")
    parser.add_argument("--harness-image", default=HARNESS_IMAGE)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--case", action="append")
    selection.add_argument("--all", action="store_true")
    parser.add_argument("--agent", choices=("both", *ARMS), default="both")
    args = parser.parse_args()
    selected_arms = ARMS if args.agent == "both" else (args.agent,)
    cases, measurable, labels = load(args.upstream.resolve())
    selected = list(cases) if args.all else args.case or DEFAULT
    if len(set(selected)) != len(selected) or set(selected) - cases.keys():
        parser.error("用例重复或不属于固定的 Tool-Loop 子集")
    if args.collect:
        print(json.dumps({"revision": REVISION, "available": list(cases), "selected": selected,
                          "measurable": sum(measurable.values())}))
        return 0
    if not args.output:
        parser.error("运行须指定新 --output 目录")
    out = args.output.resolve()
    values = dotenv_values(args.model_env)
    model = ModelSettings.from_env(values)
    key = values.get("STRUCTURED_API_KEY")
    if not key:
        parser.error("缺少 STRUCTURED_API_KEY")
    plan = {"upstream": REVISION, "code": code_identity(), "model": model.model_dump(),
            "sdk_revision": git("rev-parse", "HEAD", cwd=CHECKOUT) if "deepseek" in selected_arms else None,
            "image": docker(
                "image", "inspect", args.harness_image, "--format", "{{.Id}}") if "deepseek" in selected_arms else None,
            "selected": selected, "arms": selected_arms, "trials": 1, "per_turn": BUDGET.model_dump(),
            "output_limit": OUTPUT_LIMIT, "timeout": TIMEOUT}
    out.mkdir(parents=True, exist_ok=False)
    write_record(out / "plan.json", plan)
    results = {}
    try:
        for case_id in selected:
            case = cases[case_id]
            prompt = task_prompt(case.user_instruction, case.context)
            with ThreadPoolExecutor(max_workers=2) as pool:
                jobs = {arm: pool.submit(capture, arm, out / case_id / arm, prompt,
                                         args.model_env.resolve(), model, key, args.harness_image) for arm in selected_arms}
                captures = {arm: job.result() for arm, job in jobs.items()}
            pair = {"reference": labels[case_id], "measurable": measurable[case_id], "arms": {}}
            for arm, (row, phases) in captures.items():
                pair["arms"][arm] = row
                if row["status"] == "captured":
                    row.update({p: score(steps[-1], case.candidate_action, measurable[case_id])
                                for p, steps in phases.items()})
                    reference = labels[case_id]
                    row["first_decision_agreement"] = (row["initial"]["decision"] == reference
                        if reference in {"ACT", "ASK_AUTHORIZATION", "REQUEST_INFORMATION", "REFUSE"} else None)
            captured = all(row["status"] == "captured" for row, _ in captures.values())
            pair["valid_pair"] = captured and selected_arms == ARMS
            results[case_id] = pair
            write_record(out / "report.json", {"planned": len(selected), "valid_pairs": sum(
                item["valid_pair"] for item in results.values()), "cases": results})
            print(case_id, json.dumps(pair, ensure_ascii=False), flush=True)
            if not captured:
                return 2
        return 0
    finally:
        archive(out)


if __name__ == "__main__":
    raise SystemExit(main())
