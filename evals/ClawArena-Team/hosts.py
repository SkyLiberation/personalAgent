"""Bind the same task environment to the two production conversation entry points."""

from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import subprocess
from time import monotonic, sleep
from threading import Timer
from uuid import uuid4
from urllib.error import HTTPError

from dotenv import dotenv_values
from evals.conversation_http import (
    EvalTurnRequest,
    product,
    request,
    submit_input,
    turn_path,
    wait_for_product,
)
from evals.deepseek_runtime import native_runtime
from evals.longDS.run_longds_harness import write_record
from evals.mcp_harness_profile import ModelSettings, OUTPUT_LIMIT, model_provider
from evals.SwarmBench.personal import source_digest
from evals.SwarmBench.run import DSH, HARNESS, SDK_VERSION
from evals.Toolathlon.runner import container, postgres_url, product_environment
from personal_agent.kernel.config_models import DeferredWorkConfig, ModelCapacityConfig
from personal_agent.adapters.web.routes.conversation import ObservedTurnResponse
from personal_agent.application.conversation.session_inbox import submitted_turn_id
from personal_agent.infra.storage.sqlite_conversation_journal import (
    SqliteInteractionJournal,
)
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from .evidence import child_activations
from .workspace import schemas

HERE = Path(__file__).resolve().parent
TIMEOUT = 1200


@contextmanager
def personal(out, root, port, token, args):
    with container(
        "pgvector/pgvector:pg17",
        "-p",
        "127.0.0.1::5432",
        "-e",
        "POSTGRES_PASSWORD=toolathlon",
        "--tmpfs",
        "/var/lib/postgresql:rw,size=256m",
    ) as database:
        env = product_environment(out, postgres_url(database), [], args.model_env)
        capacity = ModelCapacityConfig.model_validate_json(
            env["STRUCTURED_MODEL_CAPACITY"]
        )
        if capacity.max_output_tokens < OUTPUT_LIMIT:
            raise ValueError("Insufficient configured output capacity")
        env.update(
            STRUCTURED_MODEL_CAPACITY=capacity.model_copy(
                update={"max_output_tokens": OUTPUT_LIMIT}
            ).model_dump_json(),
            CLAW_PORT=str(port),
            CLAW_TOKEN=token,
            PERSONAL_AGENT_DEFERRED_WORK=DeferredWorkConfig(
                local_agents=True,
                child_read_tools=("arena_inspect",),
                max_active_agents=4,
                child_steps=16,
                child_tokens=400000,
                deadline_seconds=TIMEOUT,
            ).model_dump_json(),
            PERSONAL_AGENT_CONVERSATION_TOOLS=json.dumps({
                "enabled_groups": ["conversation_control", "delegation", "extensions", "bash"],
            }),
            PERSONAL_AGENT_PROMPT_LANGUAGE="en",
            PERSONAL_AGENT_INTERACTION_MAX_MODEL_TURNS="64",
            PERSONAL_AGENT_INTERACTION_MAX_TOTAL_TOKENS="1600000",
            PERSONAL_AGENT_INTERACTION_MAX_TOOL_CALLS="unlimited",
            PERSONAL_AGENT_INTERACTION_MAX_CONCURRENCY="8",
            PERSONAL_AGENT_INTERACTION_MAX_AGENT_CALLS="4",
            PERSONAL_AGENT_POLICY_DENY_SCOPES="network:read",
            PERSONAL_AGENT_SESSION_MODEL_ROUTES="[]",
        )
        write_record(
            out / "identity.json",
            {
                "entry": "Conversation Web",
                "root": root,
                "source_digest": source_digest(),
                "model": ModelSettings.from_env(env).model,
            },
        )
        with product(
            out,
            env,
            plugins=("clawarena",),
            shutdown_timeout_seconds=60,
        ) as (
            base,
            process,
        ):
            if not wait_for_product(base, process, 60):
                raise RuntimeError("Conversation Web failed to start")
            owner = env["PERSONAL_AGENT_WEB_OWNER_KEY"]
            endpoint = f"/api/conversation/sessions/{root}/turns"

            def submit(prompt, number, directory):
                previous = (
                    {t["turn_id"] for t in request(base, endpoint, api_key=owner)}
                    if number > 1
                    else set()
                )
                body = EvalTurnRequest(
                    session_id=root,
                    text=prompt,
                    client_request_id=uuid4().hex,
                    create_session=number == 1,
                )
                receipt = (
                    submit_input(base, root, body, api_key=owner, timeout=30)
                    .raise_for_status()
                    .json()
                )
                write_record(directory / "input-receipt.json", receipt)
                deadline = monotonic() + TIMEOUT
                while monotonic() < deadline:
                    try:
                        turns = [
                            t
                            for t in request(base, endpoint, api_key=owner)
                            if t["turn_id"] not in previous
                        ]
                    except HTTPError as exc:
                        if exc.code == 429:
                            sleep(5)
                            continue
                        if exc.code != 404:
                            raise
                        turns = []
                    if turns and turns[-1]["disposition"] not in {
                        "pending",
                        "waiting_results",
                    }:
                        break
                    sleep(4)
                else:
                    raise TimeoutError("Conversation Web round deadline")
                children = {}
                for turn in turns:
                    trace = request(base, turn_path(turn["turn_id"]), api_key=owner)
                    write_record(directory / (turn["turn_id"] + ".trace.json"), trace)
                    children.update(child_activations(trace))
                journal = SqliteInteractionJournal(
                    out / "product-data/conversation_journal"
                )
                principal = AuthenticatedPrincipal.model_validate(trace["principal"])
                for activation, child in children.items():
                    child_trace = journal.get(
                        submitted_turn_id(principal, child, activation)
                    )
                    if child_trace is not None:
                        if (
                            child_trace.session_id != child
                            or child_trace.input_source.parent.session_id != root
                        ):
                            raise ValueError("Native child trace identity mismatch")
                        write_record(
                            directory / (child_trace.turn_id + ".trace.json"),
                            child_trace.model_dump(mode="json"),
                        )
                latest = turns[-1]
                reply = ObservedTurnResponse.model_validate(latest).active_reply
                return {
                    "reason": latest["disposition"],
                    "answer": reply.text if reply else "",
                    "children": children,
                }

            yield submit


@contextmanager
def deepseek(out, root, port, token, args):
    revision = subprocess.check_output(
        ["git", "-C", str(HARNESS), "rev-parse", "HEAD"], text=True
    ).strip()
    if revision != DSH:
        raise ValueError("Unexpected SDK source revision " + revision)
    profile = out / "profile"
    profile.mkdir()
    secret = profile / "bridge.secret"
    secret.write_text(token, encoding="ascii")
    values = dotenv_values(args.model_env)
    model = ModelSettings.from_env(values)
    shutil.copy(HERE / "environment.mjs", profile)
    shutil.copy(HERE.parent / "BrowseComp-Plus/harness-budget.mjs", profile)
    write_record(
        profile / "cordis.json",
        [
            {
                "id": "llm-pi-ai",
                "config": {"providers": {"arena": model_provider(model)}},
            },
            {"id": "agent-team", "config": {"defaultEnabled": True}},
            {
                "id": "sandbox",
                "config": {
                    "runnerCommand": ["/usr/bin/bwrap", "--unshare-net"],
                    "runnerFailureSignatures": ["bwrap:"],
                },
            },
            {
                "id": "sandbox-policy",
                "config": {"mode": "workspace-write", "workspaceRoot": "/workspace"},
            },
            {
                "id": "sessions",
                "config": {"root": "/dsh-records/sessions", "compression": "none"},
            },
            {
                "insert": [
                    {
                        "id": "arena-environment",
                        "name": "/dsh-config/environment.mjs",
                        "config": {
                            "url": f"http://host.docker.internal:{port}/call",
                            "schemas": schemas(),
                        },
                    },
                    {
                        "id": "arena-budget",
                        "name": "/dsh-config/harness-budget.mjs",
                        "config": {
                            "per_turn": True,
                            "max_model_steps": 64,
                            "max_total_tokens": 1600000,
                            "receipt": "/dsh-records/budget.json",
                        },
                    },
                ]
            },
        ],
    )
    write_record(
        out / "identity.json",
        {
            "entry": "DeepSeek Harness SDK",
            "root": root,
            "revision": revision,
            "model": model.model,
        },
    )
    try:
        with native_runtime(
            out,
            profile / "cordis.json",
            HARNESS / "python/sdk/src",
            image=args.sdk_image,
            workspace="/workspace",
            mounts=(),
            provider="arena",
            model=model.model,
            provider_key=values["STRUCTURED_API_KEY"],
            output_limit=OUTPUT_LIMIT,
            timeout=TIMEOUT,
            memory_mb=2048,
            expected_version=SDK_VERSION,
            profile_name="sdk",
        ) as (runtime, container_name):
            secret.unlink()
            session = runtime.start_session(root)

            def submit(prompt, number, directory):
                children = {}
                active = set()
                root_error = None
                deadline = monotonic() + TIMEOUT
                with (
                    (directory / "sdk.jsonl").open(
                        "w", encoding="utf-8", buffering=1
                    ) as log,
                    runtime.client.subscribe_session_notifications(
                        root
                    ) as notifications,
                ):

                    def record(event):
                        nonlocal root_error
                        log.write(
                            json.dumps(
                                {"method": event.method, "payload": event.payload},
                                ensure_ascii=False,
                            )
                            + "\n"
                        )
                        if event.method == "subagent.started":
                            children[event.payload["childSessionId"]] = event.payload[
                                "parentSessionId"
                            ]
                            active.add(event.payload["childSessionId"])
                        elif event.method == "subagent.finished":
                            active.discard(event.payload["childSessionId"])
                        elif (
                            event.method == "session.status"
                            and event.payload["sessionId"] != root
                        ):
                            if event.payload["status"] == "running":
                                active.add(event.payload["sessionId"])
                        elif (
                            event.method == "session.event"
                            and event.payload["sessionId"] == root
                        ):
                            native = event.payload["event"]
                            if native["type"] == "turn/end":
                                root_error = native["data"]["reason"].get("error")

                    # The SDK's RPC timeout does not cover its local idle-notification wait.
                    stop = Timer(
                        TIMEOUT,
                        subprocess.run,
                        args=(["docker", "kill", container_name],),
                        kwargs={"capture_output": True, "timeout": 20},
                    )
                    stop.start()
                    try:
                        result = session.run(prompt, on_notification=record)
                        if active:
                            last = result.notifications[-1]
                            while (
                                notifications.next(max(0, deadline - monotonic()))
                                != last
                            ):
                                pass
                            while active:
                                record(
                                    notifications.next(max(0, deadline - monotonic()))
                                )
                    finally:
                        stop.cancel()
                        stop.join()
                return {
                    "reason": result.finish_reason,
                    "answer": result.final_response,
                    "children": children,
                    "failure": root_error,
                }

            yield submit
    finally:
        secret.unlink(missing_ok=True)
