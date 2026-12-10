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
from personal_agent.application.conversation.session_inbox import submitted_turn_id
from personal_agent.application.conversation.models import DelegatedTurnSource
from personal_agent.adapters.web.auth import WEB_OWNER_PRINCIPAL
from personal_agent.adapters.web.routes.conversation import ObservedTurnResponse
from personal_agent.infra.storage.model_invocation_originals import (
    FileModelInvocationOriginals,
)
from personal_agent.infra.storage.sqlite_conversation_journal import (
    SqliteInteractionJournal,
)
from personal_agent.kernel.config_models import DeferredWorkConfig, ModelCapacityConfig
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from .mcp_world import local_name, mcp_world
from .batch import delivery_fields
from .world import REVISION, episode

TIMEOUT = 1200
GROUPS = ("conversation_control", "delegation", "extensions", "bash")
BASH_WIRE_NAME = "tool_bash"


def environment(out, database, connector, model_env):
    env = product_environment(
        out, postgres_url(database).replace("@127.0.0.1:", "@host.docker.internal:"),
        [connector.model_dump(mode="json")], model_env,
    )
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
        PERSONAL_AGENT_CONVERSATION_TOOLS=json.dumps({"enabled_groups": GROUPS}),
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
    return env


def child_activations(trace):
    for item in trace["inputs"]:
        if (
            item.get("capability_id") not in {"start_agent", "send_to_agent"}
            or item.get("status") != "succeeded"
        ):
            continue
        data = item["payload"].get("data")
        if isinstance(data, dict) and data.get("status") == "accepted":
            yield data["activation_ref"]["id"], data["child_ref"]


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


def child_evidence(out, principal, session, activations):
    """Read the run's local evidence because the public Web view hides child sessions."""
    root = out / "product-data" / "conversation_journal"
    journal = SqliteInteractionJournal(root)
    originals = FileModelInvocationOriginals(root)
    helpers, wire_tools, bash_inventories = {}, {}, {}
    for activation, child in activations.items():
        trace = journal.get(submitted_turn_id(principal, child, activation))
        if trace is None:
            continue
        source = trace.input_source
        if (
            not isinstance(source, DelegatedTurnSource)
            or source.activation_id != activation
            or source.child_session_id != child
            or source.parent.session_id != session
            or source.parent.principal != principal
        ):
            raise ValueError("Child turn does not match the accepted delegation")
        write_record(out / f"{trace.turn_id}.trace.json", trace.model_dump(mode="json"))
        helpers[activation] = [
            item.capability_id
            for item in trace.inputs
            if getattr(item, "status", None) == "succeeded"
            and getattr(item, "capability_id", "").startswith("mcp__swarmbench__")
        ]
        inventories, bash = set(), set()
        for decision in trace.model_decisions:
            for attempt in decision.attempts:
                if not attempt.dispatched:
                    continue
                raw = originals.read_wire_request(
                    trace.turn_id, decision.invocation_id, attempt.attempt_id
                )
                if (
                    raw is None
                    or sha256(raw.encode()).hexdigest() != attempt.wire_request_sha256
                ):
                    raise ValueError("Missing or inconsistent child wire request")
                names = {
                    tool["function"]["name"]
                    for tool in json.loads(raw).get("tools", [])
                }
                bash.add(BASH_WIRE_NAME in names)
                inventories.add(
                    tuple(
                        sorted(
                            name
                            for name in names
                            if name.startswith("mcp__swarmbench__")
                        )
                    )
                )
        wire_tools[activation] = sorted(inventories)
        bash_inventories[activation] = sorted(bash)
    return {
        "successful_child_tools": helpers,
        "child_wire_environment_tools": wire_tools,
        "child_wire_bash_visible": bash_inventories,
    }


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
    activations = {}
    settled = set()
    archived = set()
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
        for turn in turns:
            key = (turn["turn_id"], turn["revision"])
            if turn["disposition"] == "pending" or key in archived:
                continue
            trace = request(base, turn_path(turn["turn_id"]), api_key=owner, timeout=30)
            write_record(out / f"{turn['turn_id']}.trace.json", trace)
            archived.add(key)
            activations.update(child_activations(trace))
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
            i["work"]["id"]
            for i in items
            if i["kind"] == "work" and i["state"] == "claimed"
        }
        write_record(out / "task-outcome.json", items)
    else:
        return {
            "disposition": "input_not_bound",
            "answer": "",
            "failure": None,
            "child_activations": {},
            "claimed_results": [],
            "successful_child_tools": {},
            "child_wire_environment_tools": {},
        }
    # Collect all root turns, including a still-running turn at the deadline.
    for turn in request(
        base, f"/api/conversation/sessions/{session}/turns", api_key=owner, timeout=30
    ):
        trace = request(base, turn_path(turn["turn_id"]), api_key=owner, timeout=30)
        write_record(out / f"{turn['turn_id']}.trace.json", trace)
        activations.update(child_activations(trace))
        if AuthenticatedPrincipal.model_validate(trace["principal"]) != WEB_OWNER_PRINCIPAL:
            raise ValueError("Root observation does not belong to the Web owner")
    return {
        "disposition": latest["disposition"],
        "answer": answer,
        "failure": latest.get("failure"),
        "child_activations": activations,
        "claimed_results": sorted(settled),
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
                with linux_product(out, env, session, timeout=TIMEOUT) as (base, process):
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
        result.update(child_evidence(out, WEB_OWNER_PRINCIPAL, session, result["child_activations"]))
        return save_report(
            out, args.instance, model.model, result, elapsed, grader, expected
        )


def save_report(out, instance, model, result, elapsed, grader, expected):
    answer = result.pop("answer")
    (out / "answer.txt").write_text(answer, encoding="utf-8")
    grade = grader.evaluate(instance, answer)
    write_record(out / "grade.json", grade)
    inventories = set()
    initial = None
    for path in sorted(
        (out / "sdk").glob("*.http.request.json"),
        key=lambda f: f.stat().st_mtime_ns,
    ):
        body = json.loads(path.read_bytes())
        names = tuple(sorted(t["function"]["name"] for t in body.get("tools", [])))
        inventories.add(names)
        if initial is None:
            initial = names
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
        "wire_inventories": sorted(inventories),
        "root_environment_tools": sorted(expected.intersection(initial or ())),
        "root_wire_bash_visible": BASH_WIRE_NAME in (initial or ()),
        "finish_reason": result["disposition"],
        "completed": result["disposition"] == "answer" and bool(answer),
        "model_usage_events": len(usages),
        "reported_total_tokens": sum(usage["total_tokens"] for usage in usages),
        **delivery_fields(out, grade, answer),
        **{k: v for k, v in grade.items() if k != "evaluation_details"},
    }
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
    return report["completed"] and grade["task_score"] == 1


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
