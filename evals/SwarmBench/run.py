"""Run an isolated native DeepSeek Harness Batch Download episode."""

from __future__ import annotations

import argparse
from collections import Counter
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import subprocess
import secrets
from uuid import uuid4

from dotenv import dotenv_values

from evals.deepseek_runtime import KEY_ENV
from evals.longDS.run_longds_harness import write_record
from evals.mcp_harness_profile import (
    ModelSettings,
    OUTPUT_LIMIT,
    model_provider,
)
from .mcp_world import mcp_world
from .batch import WORKER_ONLY_ACCESS, delivery_fields, run_batch
from .world import REVISION, episode, instance_ids

DSH = "da0d9842537f4ce472691d53ad9467eaa5a0b0a8"
HERE = Path(__file__).resolve().parent
HARNESS = HERE.parent / "agents/deepseek-harness"


SDK_VERSION = "0.2.3-alpha.4"
DEFAULT_IMAGE = f"personal-agent-swarmbench-sdk:{SDK_VERSION}"
TIMEOUT = 1200
MESSAGING = ("send_message", "list_agents", "wait_agent")
LEAD_TOOLS = ("subagent", *MESSAGING)
WORKER_PRESET = "swarmbench-worker"
ROLE_DENIAL = "SwarmBench: tool outside the session role"


def make_profile(out, model, connector, root, tool_names):
    profile = out / "profile"
    profile.mkdir()
    (profile / "roles.mjs").write_bytes((HERE / "roles.mjs").read_bytes())
    server = {
        "serverName": connector.server_id,
        "transport": "streamable-http",
        "url": connector.endpoint.replace("127.0.0.1", "host.docker.internal"),
        "headers": {"Authorization": "Bearer ${credential:SWARMBENCH_TOKEN}"},
        "toolCallTimeoutMs": connector.timeout_seconds * 1000,
        "expandTemplates": True,
        "failOnStartupError": True,
    }
    worker = {
        "id": WORKER_PRESET,
        "plugins": [
            {
                "id": "download-mcp",
                "name": "@deepseek-ai/dsh-mcp-client",
                "inject": ["credentials"],
                "config": server,
            }
        ],
    }
    write_record(
        profile / "cordis.json",
        [
            {
                "id": "llm-pi-ai",
                "config": {"providers": {"swarm-model": model_provider(model)}},
            },
            {"id": "credentials", "config": {"watch": False}},
            {"id": "agent-preset-registry", "disabled": False},
            {"id": "tool-subagent-fork", "disabled": True},
            {
                "id": "tool-subagent",
                "inject": ["agentPresets"],
                "config": {
                    "provider": "spawn",
                    "toolName": "subagent",
                    "agentPreset": WORKER_PRESET,
                },
            },
            {
                "insert": [
                    {
                        "id": "worker-preset",
                        "name": "@deepseek-ai/dsh-agent-preset",
                        "config": worker,
                    },
                    {
                        "id": "swarmbench-roles",
                        "name": "/config/roles.mjs",
                        "config": {
                            "denial": ROLE_DENIAL,
                            "root": root,
                            "lead": LEAD_TOOLS,
                            "worker": [*MESSAGING, *sorted(tool_names)],
                        },
                    },
                ]
            },
        ],
    )
    return profile


def read_rows(path):
    return (
        [json.loads(line) for line in path.read_bytes().splitlines()]
        if path.exists()
        else []
    )


def session_tool_activity(events, children, root, environment_tools):
    starts = Counter(row["id"] for row in children if row["kind"] == "start")
    ends = Counter(
        row["id"] for row in children if row["kind"] == "end" and row["stop_reason"]
    )
    ids = set(starts)
    root_calls = Counter()
    calls = {}
    successes = {}
    inventories = {}
    notices = Counter()
    forbidden = {}
    denied = Counter()
    worker_tools = environment_tools.union(MESSAGING)
    for row in events:
        session, event = row["session"], row["event"]
        kind, data = event["type"], event["data"]
        if kind == "tool/call":
            name = data["name"]
            if session == root:
                root_calls[name] += 1
            if name not in (LEAD_TOOLS if session == root else worker_tools):
                forbidden[session, data["callId"]] = name
        if kind == "request/header":
            names = {t["name"] for t in data["header"].get("tools", [])}
            inventories.setdefault(session, set()).add(tuple(sorted(names)))
        if session == root and kind == "user/message":
            source = data.get("source", {})
            if (
                source.get("kind") == "subagent-settled"
                and source.get("stopReason") == "completed"
            ):
                notices[source["senderSessionId"]] += 1
        if kind == "tool/call" and data["name"] in environment_tools:
            calls[session, data["callId"]] = data["name"]
        if kind == "tool/result":
            message = data["message"]
            key = (session, message["toolCallId"])
            if (
                key in forbidden
                and message.get("isError")
                and message.get("content")
                == [{"type": "text", "text": f"Error: {ROLE_DENIAL}"}]
            ):
                denied[forbidden.pop(key)] += 1
            if key in calls and not message.get("isError"):
                successes.setdefault(session, Counter())[calls[key]] += 1
    expected = {root: set(LEAD_TOOLS), **{child: worker_tools for child in ids}}
    isolated = (
        not forbidden
        and root not in ids
        and all(row["parent"] == root for row in children)
        and set(inventories) == set(expected)
        and all(
            inventories[s] == {tuple(sorted(names))} for s, names in expected.items()
        )
    )
    completed = Counter(
        row["id"]
        for row in children
        if row["kind"] == "end" and row["stop_reason"] == "completed"
    )
    return {
        "role_isolation_verified": isolated,
        "denied_out_of_role_calls": dict(denied),
        "child_activations_settled": starts == ends and notices == completed,
        "child_environment_success": bool(ids.intersection(successes, notices)),
        "root_tool_calls": dict(root_calls),
        "child_sessions": sorted(ids),
        "completed_child_notices": sorted(ids.intersection(notices)),
        "environment_tool_calls": dict(Counter(calls.values())),
        "successful_environment_tool_calls_by_session": successes,
        "tool_inventories": {i: sorted(sets) for i, sets in inventories.items()},
    }


def save_report(out: Path, tool_names: set[str], grader) -> bool:
    events = read_rows(out / "records/events.jsonl")
    identity = json.loads((out / "identity.json").read_bytes())
    root = identity["session_id"]
    record = out / "records/sdk-result.json"
    if not record.exists():
        record = out / "records/operator-stop.json"
    result = json.loads(record.read_bytes())
    bridge_check = out / "records/bridge-check.json"
    bridge_status = (
        json.loads(bridge_check.read_bytes())["unauthenticated_bridge_status"]
        if bridge_check.exists()
        else result.get("unauthenticated_bridge_status")
    )
    usage = [
        e["event"]["data"].get("usage", {})
        for e in events
        if e["event"]["type"]
        in {"assistant/message", "assistant/attempt", "compaction/summary"}
    ]
    tokens = [u.get("totalTokens") if u else None for u in usage]
    reason = result["finish_reason"]
    answer = result["answer"] if reason == "completed" else ""
    (out / "answer.txt").write_text(answer, encoding="utf-8")
    metrics = grader.evaluate(identity["instance"], answer)
    write_record(out / "grade.json", metrics)
    report = {
        "instance": identity["instance"],
        "model": identity["model"],
        "wall_seconds": result["wall_seconds"],
        "model_usage_events": len(usage),
        "reported_total_tokens": sum(t for t in tokens if t is not None),
        "missing_token_totals": tokens.count(None),
        "finish_reason": reason,
        "tree_wait_completed": result.get("tree_wait_completed", False),
        "profile": "sdk",
        **delivery_fields(out, metrics, answer),
        "unauthenticated_bridge_status": bridge_status,
        **session_tool_activity(
            events,
            read_rows(out / "records/children.jsonl"),
            root,
            tool_names,
        ),
        **{k: v for k, v in metrics.items() if k != "evaluation_details"},
    }
    report["sdk_completed"] = bool(reason == "completed" and answer)
    report["orchestration_passed"] = all(
        (
            report["tree_wait_completed"],
            report["role_isolation_verified"],
            report["child_activations_settled"],
            report["child_environment_success"],
            bool(report["completed_child_notices"]),
        )
    )
    write_record(out / "report.json", report)
    digests = {}
    for name in (
        "identity.json",
        "snapshot.zip",
        "profile/cordis.json",
        "profile/roles.mjs",
        "profile/request.json",
        "prompt.txt",
        "records/children.jsonl",
        "records/events.jsonl",
        "records/sdk-result.json",
        "records/operator-stop.json",
        "records/bridge-check.json",
        "answer.txt",
        "grade.json",
        "report.json",
    ):
        path = out / name
        if path.is_file():
            with path.open("rb") as artifact:
                digests[name] = file_digest(artifact, "sha256").hexdigest()
    write_record(out / "checksums.json", digests)
    return (
        report["sdk_completed"]
        and report["orchestration_passed"]
        and metrics["task_score"] == 1
    )


def run(args):
    source, out = args.source.resolve(), args.out.resolve()
    revision = subprocess.check_output(
        ["git", "-C", str(HARNESS), "rev-parse", "HEAD"], text=True
    ).strip()
    if revision != DSH:
        raise ValueError(f"Expected DeepSeek Harness {DSH}, found {revision}")
    out.mkdir(parents=True, exist_ok=False)
    values = dotenv_values(args.model_env)
    model = ModelSettings.from_env(values)
    key = values.get("STRUCTURED_API_KEY")
    if not key:
        raise ValueError("Missing STRUCTURED_API_KEY")
    root = uuid4().hex
    records = out / "records"
    records.mkdir()
    records.chmod(0o777)
    image = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}}", args.image], text=True
    ).strip()
    runtime_version = subprocess.check_output(
        [
            "docker",
            "run",
            "--rm",
            image,
            "node",
            "-p",
            "require('/opt/dsh/node_modules/@deepseek-ai/dsh/package.json').version",
        ],
        text=True,
    ).strip()
    if runtime_version != SDK_VERSION:
        raise ValueError(f"Expected CLI {SDK_VERSION}, found {runtime_version}")
    bridge_token = secrets.token_urlsafe(32)
    with (
        episode(source, args.instance, out, bridge_token=bridge_token) as (
            prompt,
            schemas,
            endpoint,
            grader,
        ),
        mcp_world(schemas, endpoint, docker_client=True) as connector,
    ):
        tool_names = {f"mcp__{connector.server_id}__{s['name']}" for s in schemas}
        profile = make_profile(out, model, connector, root, tool_names)
        (out / "prompt.txt").write_text(prompt, encoding="utf-8")
        write_record(
            profile / "request.json",
            {
                "provider": "swarm-model",
                "model": model.model,
                "prompt": prompt,
                "session_id": root,
                "environment_endpoint": endpoint.replace(
                    "127.0.0.1", "host.docker.internal"
                ),
                "timeout_seconds": TIMEOUT,
                "max_output_tokens": OUTPUT_LIMIT,
            },
        )
        write_record(
            out / "identity.json",
            {
                "dataset": REVISION,
                "dsh": revision,
                "instance": args.instance,
                "model": model.model,
                "provider": model.base_url,
                "session_id": root,
                "image": image,
                "cli_version": runtime_version,
                "profile": "sdk",
                "tool_access": WORKER_ONLY_ACCESS,
                "timeout_seconds": TIMEOUT,
                "commit": subprocess.check_output(
                    ["git", "-C", str(HERE), "rev-parse", "HEAD"], text=True
                ).strip(),
                "adapter_sha256": {
                    name: sha256((HERE / name).read_bytes()).hexdigest()
                    for name in (
                        "run.py",
                        "batch.py",
                        "world.py",
                        "mcp_world.py",
                        "../mcp_harness_profile.py",
                    )
                },
                "sdk_worker_sha256": sha256(
                    (HERE / "sdk_episode.py").read_bytes()
                ).hexdigest(),
            },
        )
        name = f"swarmbench-{root}"
        command = [
            "docker",
            "run",
            "-i",
            "--rm",
            "--name",
            name,
            "--init",
            "--user",
            "1000:1000",
            "--workdir",
            "/workspace",
            "--tmpfs",
            "/workspace:rw,mode=1777",
            "--env",
            KEY_ENV,
            "--env",
            "HOME=/tmp/sdk-user",
            "--env",
            "DSH_TELEMETRY_DISABLED=1",
            "--env",
            "PYTHONPATH=/sdk",
            "--env",
            "PYTHONDONTWRITEBYTECODE=1",
        ]
        for source_path, target, mode in (
            (HARNESS / "python/sdk/src", "/sdk", "ro"),
            (HERE / "sdk_episode.py", "/runner.py", "ro"),
            (profile, "/config", "ro"),
            (records, "/records", "rw"),
        ):
            command.extend(["-v", f"{source_path}:{target}:{mode}"])
        verified = None
        try:
            with (out / "runtime.log").open("wb") as log:
                subprocess.run(
                    [*command, image, "python", "/runner.py"],
                    env={**os.environ, KEY_ENV: key},
                    input=bridge_token.encode(),
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=TIMEOUT + 90,
                    check=True,
                )
        except (KeyboardInterrupt, subprocess.TimeoutExpired) as exc:
            write_record(
                records / "operator-stop.json",
                {
                    "finish_reason": "operator_stop"
                    if isinstance(exc, KeyboardInterrupt)
                    else "host_timeout",
                    "answer": "",
                    "wall_seconds": None,
                },
            )
        finally:
            subprocess.run(
                ["docker", "rm", "-f", name], capture_output=True, timeout=20
            )
            if any(
                (records / path).exists()
                for path in ("sdk-result.json", "operator-stop.json")
            ):
                verified = save_report(out, tool_names, grader)
        if verified is None:
            raise RuntimeError(f"No SDK or operator result in {records}")
        print(out / "report.json")
        return verified


def main(default_agent="deepseek"):
    parser = argparse.ArgumentParser(
        description="Run the upstream Batch Download catalog or one episode"
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--instance", help="Run a single upstream instance")
    selection.add_argument(
        "--list", action="store_true", help="List the upstream catalog"
    )
    parser.add_argument(
        "--jobs", type=int, default=1, help="Concurrent isolated episodes in a full run"
    )
    parser.add_argument(
        "--source", type=Path, default=Path(".tmp/swarmbench-source.git")
    )
    parser.add_argument("--model-env", type=Path, default=Path(".env"))
    parser.add_argument("--image", default=DEFAULT_IMAGE, help="DeepSeek SDK image")
    parser.add_argument(
        "--agent", choices=("deepseek", "personal"), default=default_agent
    )
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.list:
        print("\n".join(instance_ids(args.source)))
        raise SystemExit(0)
    if args.out is None or args.jobs < 1:
        parser.error("Running requires --out and a positive --jobs")
    if args.instance is None:
        passed = run_batch(args, instance_ids(args.source))
    elif args.agent == "personal":
        from .personal import run as run_personal

        passed = run_personal(args)
    else:
        passed = run(args)
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
