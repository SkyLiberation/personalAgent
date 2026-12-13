"""Collect, run and grade a five-question LongMemEval-S comparison."""

from __future__ import annotations

import argparse
from importlib import import_module
import json
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

from dotenv import dotenv_values
from pydantic import TypeAdapter

from evals.longDS.run_longds_harness import write_record
from evals.run_deepseek_harness import sha256

from .data import DATA_REVISION, DATA_SHA256, HistorySession, Message, Sample, load_samples
from .grade import SIDES, score
from .history import READ_DESCRIPTION, SEARCH_DESCRIPTION, serve

agents = import_module("evals.BrowseComp-Plus.agents")
shared = import_module("evals.BrowseComp-Plus.run")
question_model = import_module("evals.BrowseComp-Plus.data").Question
TOOLS = agents.QuestionTools(
    "longmemeval", {"search": SEARCH_DESCRIPTION, "get_document": READ_DESCRIPTION}, "longmemeval_history",
)
BUDGET = agents.RunBudget(max_model_steps=16, max_total_tokens=500_000)
PROBE = question_model(
    query_id="environment-probe",
    query="Search prior conversations for the observatory calibration note, "
    "read the full matching session, and state the date of that session.",
)
PROBE_HISTORY = (
    HistorySession(
        session_id="session-01", date="2023/03/15 (Wed) 09:00",
        messages=(Message(role="user", content="I filed the observatory calibration note after testing the telescope."),),
    ),
)


def capture(args: argparse.Namespace, samples: tuple[Sample, ...]) -> None:
    values = dotenv_values(args.model_env)
    model = agents.ModelSettings.from_env(values)
    output = args.output
    output.mkdir(parents=True)
    sides = SIDES if args.agent == "both" else (args.agent,)
    plan = {
        "sides": sides,
        "code": shared.code_identity(),
        "dataset_revision": DATA_REVISION,
        "dataset_sha256": DATA_SHA256,
        "query_ids": [sample.question_id for sample in samples],
        "trials_per_side": 1,
        "chat_model": model.model,
        "chat_host": urlsplit(model.base_url).hostname,
        "harness_image": args.harness_image,
        "budget": BUDGET.model_dump(mode="json"),
        "timeout_seconds": agents.TIMEOUT,
        "output_limit": agents.OUTPUT_LIMIT,
        "tool_names": list(TOOLS.descriptions),
        "preflight_only": args.preflight_only,
    }
    write_record(output / "plan.json", plan)

    def pair(question, history: tuple[HistorySession, ...]) -> dict:
        case = output / question.query_id
        case.mkdir()
        write_record(case / "input.json", question.model_dump(mode="json"))
        (case / "history.json").write_bytes(TypeAdapter(tuple[HistorySession, ...]).dump_json(history))
        results = {}
        for side in sides:
            state = case / f"{side}-history"
            log = case / f"{side}-mcp.jsonl"
            began = monotonic()
            with serve(history, state, log) as port:
                if side == "personal":
                    result = shared.run_side(
                        lambda directory: agents.personal(
                            question, directory, port, args.model_env, model, BUDGET, tools=TOOLS,
                        ), case / side, log,
                    )
                else:
                    result = shared.run_side(
                        lambda directory: agents.harness(
                            question, directory, port, values, model, args.harness_image, BUDGET, tools=TOOLS,
                        ), case / side, log,
                    )
            write_record(case / side / "elapsed.json", {"seconds": monotonic() - began})
            results[side] = result
        return results

    try:
        probe = pair(PROBE, PROBE_HISTORY)
        if not all(shared.probe_succeeded(result, output / PROBE.query_id / side)
                   for side, result in probe.items()):
            raise RuntimeError("Selected solvers must reach the same history tools before the real questions run")
        if not args.preflight_only:
            for sample in samples:
                pair(question_model(query_id=sample.question_id, query=sample.dated_question), sample.history)
    finally:
        shared.seal(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("collect", "run", "grade"):
        command = commands.add_parser(name)
        command.add_argument("--source", type=Path, required=True)
        if name != "collect":
            command.add_argument("--output", type=Path, required=True)
            command.add_argument("--model-env", type=Path, default=Path(".env"))
        if name == "run":
            command.add_argument("--agent", choices=("both", *SIDES), default="both")
            command.add_argument("--query-id")
            command.add_argument("--harness-image", default=shared.IMAGE)
            command.add_argument("--preflight-only", action="store_true")
        if name == "grade":
            command.add_argument("--capture", type=Path, required=True)
    args = parser.parse_args()
    for name, value in vars(args).items():
        if isinstance(value, Path):
            setattr(args, name, value.resolve())
    samples = load_samples(args.source)
    if args.command == "collect":
        print(json.dumps([
            {"id": item.question_id, "type": item.question_type,
             "abstention": item.abstention, "sessions": len(item.haystack_sessions)}
            for item in samples
        ]))
    elif args.command == "run":
        selected = tuple(item for item in samples if args.query_id is None or item.question_id == args.query_id)
        if not selected:
            parser.error("题号不在固定样本中")
        capture(args, selected)
    else:
        shared.require_seal(args.capture)
        plan = json.loads((args.capture / "plan.json").read_bytes())
        selected = tuple(item for item in samples if item.question_id in plan["query_ids"])
        if (not selected or plan["dataset_sha256"] != DATA_SHA256
                or plan["query_ids"] != [item.question_id for item in selected]):
            raise ValueError("采集计划和固定样本不匹配")
        args.output.mkdir(parents=True)
        try:
            write_record(args.output / "capture.json", {"sha256": sha256(args.capture / "checksums.sha256")})
            summary = score(args.source, dotenv_values(args.model_env), samples, args.capture, args.output, plan["query_ids"], tuple(plan["sides"]))
            print(json.dumps({key: summary[key] for key in ("scored_pairs", "scored", "passed")}))
        finally:
            shared.seal(args.output)


if __name__ == "__main__":
    main()
