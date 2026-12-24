"""Host one native Conversation team and archive its actual member activity."""

from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from evals.conversation_http import EvalSession, EvalTurnRequest, product, submit_session_input, wait_for_product, wait_for_session
from evals.longDS.run_longds_harness import write_record
from evals.mcp_harness_profile import ModelSettings, OUTPUT_LIMIT
from evals.SwarmBench.personal import source_digest
from evals.Toolathlon.runner import container, postgres_url, product_environment
from personal_agent.adapters.web.auth import WEB_OWNER_PRINCIPAL
from personal_agent.plugins.session.session_persistence_jsonl.infra.model_originals import FileModelInvocationOriginals
from personal_agent.plugins.session.session_persistence_jsonl.infra.reader import JsonlSessionReader
from personal_agent.kernel.config_models import DeferredWorkConfig, ModelCapacityConfig

from .profile import ACTIVATIONS, ACTIVE_MEMBERS, RUN_LIMITS, TIMEOUT, limits


def product_data(out: Path) -> Path:
    path = (out / "product-data").resolve()
    # The product appends turn, invocation, and attempt IDs when storing original requests.
    value = str(path)
    if os.name != "nt" or value.startswith("\\\\?\\"):
        return path
    return Path("\\\\?\\UNC\\" + value[2:] if value.startswith("\\\\") else "\\\\?\\" + value)


def team_trace(out, root):
    history, tasks, children, calls, actions = [], {}, {}, Counter(), []
    with (out / "web.log").open(encoding="utf-8") as stream:
        for line in stream:
            if " | tool.audit | " not in line:
                continue
            event = json.loads(line.split(" | tool.audit | ", 1)[1])
            actor, name = event["session_id"], event["tool_name"]
            result = event["output"]
            data = result.get("data") or {}
            calls[name] += 1
            action = {"actor": actor, "tool": name, "turn": event["turn_id"], "call": event["tool_call_id"],
                      "ok": result["ok"], "error": result.get("error")}
            if name in {"send_to_agent", "start_agent", "close_agent"}:
                action["input"] = event["input"]
                action["result"] = data
            actions.append(action)
            if name == "start_agent" and result["ok"]:
                children[data["child_ref"]] = actor
            if name in {"team_task_create", "team_task_update"} and result["ok"]:
                history.append({**action, "operation": event["input"].get("action", "create"), "task": data})
                tasks[data["task_id"]] = data

    directory = product_data(out) / "conversation_journal"
    journal = JsonlSessionReader(directory)
    originals = FileModelInvocationOriginals(directory)
    inventory = {}
    for actor in (root, *children):
        names = set()
        for trace in journal.session_runs(principal=WEB_OWNER_PRINCIPAL, session_id=actor):
            write_record(out / f"{trace.turn_id}.trace.json", trace.model_dump(mode="json"))
            for decision in trace.model_decisions:
                for attempt in decision.attempts:
                    if not attempt.dispatched:
                        continue
                    raw = originals.read_wire_request(trace.turn_id, decision.invocation_id, attempt.attempt_id)
                    if raw is None or sha256(raw.encode()).hexdigest() != attempt.wire_request_sha256:
                        raise ValueError("Missing original model request")
                    names.update(t["function"]["name"] for t in json.loads(raw).get("tools", []))
        inventory[actor] = sorted(names)
    return {"root": root, "children": children, "tool_calls": dict(calls), "actions": actions,
            "wire_tools": inventory, "task_history": history, "final_tasks": list(tasks.values())}


def submit_and_wait(base, owner, prompt, out, root):
    body = EvalTurnRequest(session_id=root, text=prompt, client_request_id=uuid4().hex)
    write_record(out / "request.json", body.model_dump(mode="json"))
    receipt = submit_session_input(base, body, api_key=owner, timeout=15)
    write_record(out / "input-receipt.json", receipt.model_dump(mode="json"))
    try:
        idle = wait_for_session(base, receipt, api_key=owner, timeout=TIMEOUT)
    except TimeoutError:
        return {"finish_reason": "timeout", "answer": ""}
    write_record(out / "session-wait.json", idle.model_dump(mode="json"))
    return {"finish_reason": idle.disposition, "answer": idle.answer}


def run_personal(out: Path, prompt: str, env_file: Path, url: str, token: str, seal):
    opening = EvalSession()
    root = opening.session_id
    with container("pgvector/pgvector:pg17", "-p", "127.0.0.1::5432", "-e", "POSTGRES_PASSWORD=toolathlon",
                   "--tmpfs", "/var/lib/postgresql:rw,size=256m") as db:
        env = product_environment(out, postgres_url(db), [], env_file)
        model = ModelSettings.from_env(env)
        capacity = ModelCapacityConfig.model_validate_json(env["STRUCTURED_MODEL_CAPACITY"])
        if capacity.max_output_tokens < OUTPUT_LIMIT:
            raise ValueError("Insufficient model output capacity")
        config = DeferredWorkConfig(local_agents=True,
                                    max_active_agents=ACTIVE_MEMBERS, deadline_seconds=TIMEOUT)
        env.update(
            PERSONAL_AGENT_DATA_DIR=str(product_data(out)),
            STRUCTURED_MODEL_CAPACITY=capacity.model_copy(update={"max_output_tokens": OUTPUT_LIMIT}).model_dump_json(),
            COOPER_SHELL_URL=f"http://127.0.0.1:{urlsplit(url).port}/shell", COOPER_SHELL_TOKEN=token,
            PERSONAL_AGENT_DEFERRED_WORK=config.model_dump_json(), PERSONAL_AGENT_PROMPT_LANGUAGE="zh",
            PERSONAL_AGENT_CONVERSATION_TOOLS=json.dumps({"enabled_groups": [
                "extensions", "conversation_control", "delegation", "agent_teams"]}),
            PERSONAL_AGENT_INTERACTION_MAX_MODEL_TURNS=str(RUN_LIMITS.max_model_steps),
            PERSONAL_AGENT_INTERACTION_MAX_TOTAL_TOKENS=str(RUN_LIMITS.max_total_tokens),
            PERSONAL_AGENT_INTERACTION_MAX_TOOL_CALLS="unlimited", PERSONAL_AGENT_INTERACTION_MAX_AGENT_CALLS=str(ACTIVATIONS),
            PERSONAL_AGENT_POLICY_DENY_SCOPES="network:read", PERSONAL_AGENT_SESSION_MODEL_ROUTES="[]",
        )
        write_record(out / "identity.json", {"entry": "Conversation Web", "root": root, "model": model.model,
                     "source_sha256": source_digest(), "limits": limits(personal=True),
                     "deferred": config.model_dump(mode="json")})
        try:
            with product(out, env, plugins=("cooperbench",)) as (base, process):
                if not wait_for_product(base, process, 60):
                    raise RuntimeError("Conversation Web did not start")
                opening.create(base, env["PERSONAL_AGENT_WEB_OWNER_KEY"])
                seal(submit_and_wait(base, env["PERSONAL_AGENT_WEB_OWNER_KEY"], prompt, out, root))
        finally:
            if (out / "sealed-tree.json").exists():
                write_record(out / "team.json", team_trace(out, root))
