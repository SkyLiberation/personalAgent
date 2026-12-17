"""Run a Batch Download instance through the production Conversation Web entry."""

from hashlib import file_digest, sha256
import json
from pathlib import Path
import secrets
import subprocess
from time import monotonic, sleep
from urllib.error import HTTPError
from uuid import uuid4

from evals.conversation_http import (
    EvalTurnRequest,
    request,
    submit_input,
    turn_path,
    wait_for_product,
)
from evals.longDS.run_longds_harness import write_record
from evals.linux_product import IMAGE, linux_product
from evals.mcp_harness_profile import ModelSettings, OUTPUT_LIMIT
from evals.Toolathlon.runner import container, postgres_url, product_environment
from personal_agent.adapters.web.auth import WEB_OWNER_PRINCIPAL
from personal_agent.adapters.web.routes.conversation import ObservedTurnResponse
from personal_agent.kernel.config_models import DeferredWorkConfig, ModelCapacityConfig, Profile
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from .batch import CONVERSATION_WORKER_ACCESS, delivery_fields
from .mcp_world import local_name, mcp_world
from .personal_roles import LEAD, role_evidence, worker_preset
from .world import REVISION, episode

TIMEOUT = 1200


def environment(out, database, connector, model_env):
    env = product_environment(
        out, postgres_url(database).replace("@127.0.0.1:", "@host.docker.internal:"),
        [connector.model_dump(mode="json")], model_env,
    )
    preset = worker_preset({local_name(tool.remote_name) for tool in connector.tools})
    plugins = tuple(dict.fromkeys((*LEAD.names, *preset.names)))
    profile = Profile(plugins=plugins, presets=(LEAD, preset), roots=(LEAD.id,))
    config = DeferredWorkConfig(
        local_agents=True,
        child_tokens=400_000,
        child_steps=16,
        max_active_agents=4,
        deadline_seconds=TIMEOUT,
    )
    capacity = ModelCapacityConfig.model_validate_json(env["STRUCTURED_MODEL_CAPACITY"])
    if capacity.max_output_tokens < OUTPUT_LIMIT:
        raise ValueError("Model output capacity below the declared budget")
    env.update(
        STRUCTURED_MODEL_CAPACITY=capacity.model_copy(
            update={"max_output_tokens": OUTPUT_LIMIT}
        ).model_dump_json(),
        PERSONAL_AGENT_DEFERRED_WORK=config.model_dump_json(),
        PERSONAL_AGENT_PROFILE=profile.model_dump_json(),
        PERSONAL_AGENT_CONVERSATION_TOOLS="{}",
        PERSONAL_AGENT_ANSWER_RESULT="{}",
        PERSONAL_AGENT_PROMPT_LANGUAGE="en",
        PERSONAL_AGENT_INTERACTION_MAX_MODEL_TURNS="64",
        PERSONAL_AGENT_INTERACTION_MAX_TOTAL_TOKENS="1600000",
        PERSONAL_AGENT_INTERACTION_MAX_TOOL_CALLS="unlimited",
        PERSONAL_AGENT_INTERACTION_MAX_CONCURRENCY="8",
        PERSONAL_AGENT_INTERACTION_MAX_AGENT_CALLS="4",
        PERSONAL_AGENT_POLICY_DENY_SCOPES="network:read",
        PERSONAL_AGENT_SESSION_MODEL_ROUTES="[]",
    )
    write_record(out / "deferred-config.json", config.model_dump(mode="json"))
    write_record(out / "profile.json", profile.model_dump(mode="json"))
    return env


def outcome_work(base, owner, session, origin):
    path = f"/api/conversation/sessions/{session}/tasks/{origin}?limit=100"
    page = request(base, path, api_key=owner, timeout=30)
    items = list(page["items"])
    while page["next"]:
        page = request(
            base,
            path + f"&at={page['cursor']}&after={page['next']}",
            api_key=owner,
            timeout=30,
        )
        items.extend(page["items"])
    return items


def run_conversation(base, owner, prompt, out, session, *, timeout=TIMEOUT, on_delivery=None):
    body = EvalTurnRequest(
        session_id=session,
        text=prompt,
        client_request_id=uuid4().hex,
        create_session=True,
    )
    write_record(out / "request.json", body.model_dump(mode="json"))
    response = submit_input(base, session, body, api_key=owner, timeout=15)
    receipt = response.raise_for_status().json()
    write_record(out / "input-receipt.json", receipt)
    origin = receipt["bound_turn_id"]
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        try:
            turns = request(
                base,
                f"/api/conversation/sessions/{session}/turns",
                api_key=owner,
                timeout=30,
            )
        except HTTPError as exc:
            if exc.code != 404 or origin:
                raise
            # An accepted input can still be queued before the first turn is materialized.
            turns = []
        if not turns:
            sleep(2)
            continue
        origin = origin or turns[0]["turn_id"]
        latest = turns[-1]
        if latest["disposition"] not in {"pending", "waiting_results"}:
            # The product's answer gate already waits for unfinished child activations.
            break
        sleep(2)
    else:
        latest = {"disposition": "timeout", "active_reply": None}
    reply = (ObservedTurnResponse.model_validate(latest).active_reply
             if latest["disposition"] != "timeout" else None)
    answer = reply.text if reply else ""
    if origin and on_delivery is not None:
        on_delivery({"finish_reason": latest["disposition"], "answer": answer})
    if origin:
        items = outcome_work(base, owner, session, origin)
        settled = {
            i["work"]["id"]: i["status"]
            for i in items
            if i["kind"] == "work" and i["work"]["kind"] == "activation" and i["state"] == "claimed"
        }
        write_record(out / "task-outcome.json", items)
    else:
        return {
            "disposition": "input_not_bound",
            "answer": "",
            "failure": None,
            "claimed_results": [],
            "successful_results": [],
        }
    # Collect all root turns, including a still-running turn at the deadline.
    for turn in request(
        base, f"/api/conversation/sessions/{session}/turns", api_key=owner, timeout=30
    ):
        trace = request(base, turn_path(turn["turn_id"]), api_key=owner, timeout=30)
        write_record(out / f"{turn['turn_id']}.trace.json", trace)
        if AuthenticatedPrincipal.model_validate(trace["principal"]) != WEB_OWNER_PRINCIPAL:
            raise ValueError("Root observation does not belong to the Web owner")
    return {
        "disposition": latest["disposition"],
        "answer": answer,
        "failure": latest.get("failure"),
        "claimed_results": sorted(settled),
        "successful_results": sorted(key for key, status in settled.items() if status == "succeeded"),
    }


def run(args):
    args.out.mkdir(parents=True, exist_ok=False)
    out = args.out.resolve()
    session = "swarm-" + uuid4().hex
    token = secrets.token_urlsafe(32)
    with (
        episode(args.source.resolve(), args.instance, out, bridge_token=token) as (
            prompt,
            schemas,
            endpoint,
            grader,
        ),
        mcp_world(schemas, endpoint, docker_client=True) as host_connector,
    ):
        connector = host_connector.model_copy(update={
            "endpoint": host_connector.endpoint.replace("127.0.0.1", "host.docker.internal"),
            "authorization": f"Bearer {token}",
        })
        (out / "prompt.txt").write_text(prompt, encoding="utf-8")
        with container(
            "pgvector/pgvector:pg17",
            "-p",
            "127.0.0.1::5432",
            "-e",
            "POSTGRES_PASSWORD=toolathlon",
            "--tmpfs",
            "/var/lib/postgresql:rw,size=256m",
        ) as db:
            env = environment(out, db, connector, args.model_env)
            model = ModelSettings.from_env(env)
            write_record(
                out / "identity.json",
                {
                    "dataset": REVISION,
                    "instance": args.instance,
                    "session": session,
                    "model": model.model,
                    "entry": "Conversation Web",
                    "tool_access": CONVERSATION_WORKER_ACCESS,
                    "timeout_seconds": TIMEOUT,
                    "limits": {name: value for name, value in env.items()
                               if name.startswith("PERSONAL_AGENT_INTERACTION_MAX_")},
                    "output_tokens": OUTPUT_LIMIT,
                    "adapter_sha256": {name: sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                                       for name in ("personal.py", "personal_roles.py", "world.py", "mcp_world.py", "batch.py")},
                    "image": subprocess.check_output(
                        ["docker", "image", "inspect", IMAGE, "--format", "{{.Id}}"], text=True,
                    ).strip(),
                    "revision": subprocess.check_output(
                        ["git", "rev-parse", "HEAD"], text=True
                    ).strip(),
                    "source_digest": source_digest(),
                },
            )
            elapsed = None
            try:
                with linux_product(out, env, session, timeout=TIMEOUT) as (base, process, _):
                    if not wait_for_product(base, process, 60):
                        raise RuntimeError("Conversation Web failed to start")
                    owner = env["PERSONAL_AGENT_WEB_OWNER_KEY"]
                    inventory = request(
                        base, "/api/capabilities/inventory", api_key=owner
                    )
                    expected = {local_name(s["name"]) for s in schemas}
                    actual = {
                        t["local_tool_name"]
                        for t in inventory["mcp_connectors"]
                        if t["discovery_state"] == "discovered"
                    }
                    if actual != expected:
                        raise RuntimeError(
                            f"Unexpected MCP inventory: {sorted(actual)}"
                        )
                    started = monotonic()
                    try:
                        result = run_conversation(base, owner, prompt, out, session)
                    except Exception as exc:
                        write_record(
                            out / "driver-failure.json",
                            {"exception": type(exc).__name__, "detail": str(exc)},
                        )
                        raise
                    elapsed = monotonic() - started
            except Exception as exc:
                if elapsed is None or process.poll() is None:
                    raise
                # The product returned a terminal observation before its launcher failed to close.
                write_record(
                    out / "cleanup-failure.json",
                    {"exception": type(exc).__name__, "detail": str(exc)},
                )
        result.update(role_evidence(out, WEB_OWNER_PRINCIPAL, session, result, expected))
        return save_report(
            out, args.instance, model.model, result, elapsed, grader
        )


def save_report(out, instance, model, result, elapsed, grader):
    answer = result.pop("answer")
    (out / "answer.txt").write_text(answer, encoding="utf-8")
    grade = grader.evaluate(instance, answer)
    write_record(out / "grade.json", grade)
    responses = [
        json.loads(path.read_bytes()).get("response") or {}
        for path in (out / "sdk").glob("*.candidate.response.json")
    ]
    usages = [response["usage"] for response in responses if response.get("usage")]
    report = {
        "instance": instance,
        "model": model,
        "wall_seconds": round(elapsed, 3),
        **result,
        "finish_reason": result["disposition"],
        "completed": result["disposition"] == "answer" and bool(answer),
        "model_usage_events": len(usages),
        "reported_total_tokens": sum(usage["total_tokens"] for usage in usages),
        **delivery_fields(out, grade, answer),
        **{k: v for k, v in grade.items() if k != "evaluation_details"},
    }
    report["orchestration_passed"] = (
        report["completed"] and report["role_isolation_verified"]
        and report["child_activations_settled"] and report["child_environment_success"]
    )
    write_record(out / "report.json", report)
    checksums = {}
    for path in [
        *(p for p in out.glob("*.json") if p.name != "checksums.json"),
        *out.glob("*.jsonl"),
        out / "prompt.txt",
        out / "answer.txt",
        out / "snapshot.zip",
    ]:
        with path.open("rb") as f:
            checksums[path.name] = file_digest(f, "sha256").hexdigest()
    write_record(out / "checksums.json", checksums)
    print(out / "report.json")
    return report["orchestration_passed"] and grade["task_score"] == 1


def source_digest() -> str:
    """Fingerprint the product working tree, including uncommitted source and prompts."""
    root = Path(__file__).resolve().parents[2]
    names = (
        subprocess.check_output(
            [
                "git",
                "-C",
                str(root),
                "ls-files",
                "-co",
                "--exclude-standard",
                "-z",
                "--",
                "src/personal_agent",
            ]
        )
        .decode("utf-8")
        .split("\0")
    )
    digest = sha256()
    for name in sorted(filter(None, names)):
        path = root / name
        if path.is_file():
            digest.update(name.encode() + b"\0" + sha256(path.read_bytes()).digest())
    return digest.hexdigest()


if __name__ == "__main__":
    from .run import main

    main(default_agent="personal")
