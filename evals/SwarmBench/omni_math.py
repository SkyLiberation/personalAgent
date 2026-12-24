"""SwarmBench Omni-MATH: parallel native hosts and host-side upstream grading."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import io
from pathlib import Path
import subprocess
import sys
from threading import Barrier
from time import monotonic
from uuid import uuid4
from zipfile import ZipFile

from dotenv import dotenv_values

from evals.conversation_http import (
    EvalSession, EvalTurnRequest, WebSettingsSnapshot, product, submit_turn, wait_for_product,
)
from evals.deepseek_runtime import native_runtime
from evals.longDS.run_longds_harness import write_record
from evals.mcp_conversations import BUDGET, HARNESS_IMAGE, TIMEOUT, audit_personal_wire
from evals.mcp_harness_profile import (
    OUTPUT_LIMIT, ModelSettings, QuestionTools, RunBudget, write_harness_profile,
)
from evals.run_deepseek_harness import SDK_SOURCE
from evals.Toolathlon.runner import container, docker, postgres_url, product_environment
from personal_agent.adapters.web.routes.conversation import ConversationTurnResponse
from personal_agent.kernel.config_models import ModelCapacityConfig

from .personal import source_digest
from .world import REVISION


def load_dataset(source: Path, directory: Path):
    files = ["benchmark/schemas", "benchmark/tasks/omni_math", "data/Omni-MATH/task.jsonl"]
    archive = subprocess.check_output([
        "git", "-C", str(source), "-c", "core.protectNTFS=false", "-c", "core.autocrlf=false", "archive",
        "--format=zip", REVISION + ":swarm-bench", *files,
    ])
    with ZipFile(io.BytesIO(archive)) as bundle:
        bundle.extractall(directory)
    sys.path.insert(0, str(directory))
    from benchmark.tasks.omni_math.dataset import OmniMathDatasetAdapter

    return OmniMathDatasetAdapter(directory / "data/Omni-MATH/task.jsonl")


def run_sdk(out, model, key, prompt, ready):
    tools = QuestionTools("swarmbench", {}, "Omni-MATH")
    profile = write_harness_profile(out / "profile", None, model, BUDGET, tools=tools, per_turn=True)
    workspace = out / "workspace"
    workspace.mkdir()
    with native_runtime(
        out, profile, SDK_SOURCE, image=HARNESS_IMAGE, workspace="/workspace",
        mounts=(f"type=bind,source={workspace},target=/workspace,readonly",),
        provider=tools.provider, model=model.model, provider_key=key,
        output_limit=OUTPUT_LIMIT, timeout=TIMEOUT, memory_mb=768,
    ) as (driver, name):
        receipt = out / "runtime-records/effective-budget.json"
        if RunBudget.model_validate_json(receipt.read_bytes()) != BUDGET or docker("exec", name, "ls", "-A", "/workspace"):
            raise ValueError("Harness budget or blank workspace differs from selection")
        session = driver.start_session(uuid4().hex)
        ready.wait()
        started = monotonic()
        submitted = datetime.now(timezone.utc).isoformat()
        result = session.run(prompt)
        seconds = monotonic() - started
        write_record(out / "events.json", result.events)
        headers = [event["data"]["header"] for event in result.events if event["type"] == "request/header"]
        if not headers or any(header.get("tools") for header in headers):
            raise ValueError("Expected an Omni-MATH request without external tools")
        return result.final_response or "", {
            "session": session.id, "finish_reason": result.finish_reason, "submitted_utc": submitted,
            "seconds": round(seconds, 3), "model_requests": len(headers),
        }


def run_web(out, model, model_env, prompt, ready):
    with container("pgvector/pgvector:pg17", "-p", "127.0.0.1::5432", "-e",
                   "POSTGRES_PASSWORD=toolathlon", "--tmpfs", "/var/lib/postgresql:rw,size=256m") as db:
        env = product_environment(out, postgres_url(db), [], model_env)
        cap = ModelCapacityConfig.model_validate_json(env["STRUCTURED_MODEL_CAPACITY"])
        if cap.max_output_tokens < OUTPUT_LIMIT:
            raise ValueError("Insufficient output capacity")
        env.update(
            STRUCTURED_MODEL_CAPACITY=cap.model_copy(update={"max_output_tokens": OUTPUT_LIMIT}).model_dump_json(),
            PERSONAL_AGENT_PROMPT_LANGUAGE="en", PERSONAL_AGENT_SESSION_MODEL_ROUTES="[]",
            PERSONAL_AGENT_CONVERSATION_TOOLS='{"enabled_groups":["conversation_control"]}',
            PERSONAL_AGENT_E2E_TRACE_DIR=str(out / "e2e"), PERSONAL_AGENT_PRODUCT_EVIDENCE_DIR=str(out / "product"),
            PERSONAL_AGENT_INTERACTION_MAX_MODEL_TURNS=str(BUDGET.max_model_steps),
            PERSONAL_AGENT_INTERACTION_MAX_TOTAL_TOKENS=str(BUDGET.max_total_tokens),
            PERSONAL_AGENT_INTERACTION_MAX_TOOL_CALLS="unlimited", PERSONAL_AGENT_INTERACTION_MAX_CONCURRENCY="1",
        )
        with product(out, env, sdk_directory=out / "sdk") as (base, proc):
            if not wait_for_product(base, proc, 60):
                raise RuntimeError("Conversation Web startup failed")
            settings = WebSettingsSnapshot.model_validate_json((out / "web-settings.json").read_bytes())
            budget = settings.budget
            if (settings.structured.model != model.model or settings.session_goal_enabled
                    or settings.conversation_tools.enabled_groups != ("conversation_control",)
                    or (budget.max_model_turns, budget.max_total_tokens, budget.max_tool_calls, budget.max_concurrency)
                    != (BUDGET.max_model_steps, BUDGET.max_total_tokens, None, 1)):
                raise ValueError("Conversation Web selection and effective settings differ")
            body = EvalTurnRequest(session_id=EvalSession().create(base, env["PERSONAL_AGENT_WEB_OWNER_KEY"]), client_request_id=uuid4().hex, text=prompt)
            ready.wait()
            started = monotonic()
            submitted = datetime.now(timezone.utc).isoformat()
            result = submit_turn(base, body, timeout=TIMEOUT, api_key=env["PERSONAL_AGENT_WEB_OWNER_KEY"])
            seconds = monotonic() - started
            (out / "reply.json").write_bytes(result.content)
            turn = ConversationTurnResponse.model_validate_json(result.raise_for_status().content)
            return turn.message.content, {
                "session": turn.session_id, "finish_reason": turn.disposition, "submitted_utc": submitted,
                "seconds": round(seconds, 3), "model_requests": audit_personal_wire(out, set(), model.model),
            }


def collect(out, host, ready, *args):
    out.mkdir()
    try:
        answer, facts = host(out, *args, ready)
        (out / "answer.txt").write_bytes(answer.encode())
        write_record(out / "run.json", facts)
        return answer, facts
    except Exception as exc:
        ready.abort()
        write_record(out / "error.json", {"error": type(exc).__name__, "detail": str(exc)})
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(".tmp/swarmbench-source.git"))
    parser.add_argument("--model-env", type=Path, default=Path(".env"))
    parser.add_argument("--out", type=Path, required=True)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--instance", action="append")
    selection.add_argument("--list", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    dataset = load_dataset(args.source, out / "upstream")
    ids = dataset.list_instance_ids()
    if args.list:
        print("\n".join(ids))
        return
    if len(set(args.instance)) != len(args.instance) or set(args.instance) - set(ids):
        parser.error("expected distinct upstream Omni-MATH instance IDs")
    values = dotenv_values(args.model_env)
    model = ModelSettings.from_env(values)
    key = values["STRUCTURED_API_KEY"]
    from benchmark.tasks.omni_math.evaluator import OmniMathEvaluator

    judge = OmniMathEvaluator(dataset, {"model": {
        "model_name": model.model, "api_key": key, "base_url": model.base_url, "temperature": 0.0,
        "generate_kwargs": {"max_tokens": 4096}, "timeout": 300,
    }})
    write_record(out / "manifest.json", {
        "revision": REVISION, "instances": args.instance, "model": model.model_dump(), "trials": 1,
        "budget": BUDGET.model_dump(), "output_tokens": OUTPUT_LIMIT, "timeout_seconds": TIMEOUT,
        "personal_source_sha256": source_digest(), "code_head": subprocess.check_output(["git","rev-parse","HEAD"], text=True).strip(),
        "entry_sha256": sha256(Path(__file__).read_bytes()).hexdigest(), "judge_output_tokens": 4096,
    })
    for instance in args.instance:
        # The product journals immutable requests below this path on Windows.
        case = out / f"case-{ids.index(instance) + 1:03d}"
        case.mkdir()
        prompt = dataset.get(instance).prompt
        (case / "prompt.txt").write_bytes(prompt.encode())
        ready = Barrier(2, timeout=120)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = {
                "deepseek": pool.submit(collect, case / "deepseek", run_sdk, ready, model, key, prompt),
                "personal": pool.submit(collect, case / "personal", run_web, ready, model, args.model_env, prompt),
            }
        for side, result in futures.items():
            answer, facts = result.result()
            if facts["finish_reason"] not in {"completed", "answer"} or not answer:
                print(instance, side, facts["finish_reason"])
                continue
            grade = judge.evaluate(instance, answer)
            write_record(case / side / "grade.json", grade)
            print(instance, side, grade["judge_label"], facts["seconds"])


if __name__ == "__main__":
    main()
