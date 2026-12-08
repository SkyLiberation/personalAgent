"""Run one blind Gaia2 episode on the pinned DeepSeek SDK and its native scheduler."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterator, Mapping
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from uuid import uuid4

from dotenv import dotenv_values

from evals.deepseek_runtime import KEY_ENV
from evals.mcp_harness_profile import (
    ModelSettings, OUTPUT_LIMIT, QuestionTools, RunBudget, write_harness_profile,
)
from evals.run_deepseek_harness import sha256 as file_hash


VERSION = "0.2.3-alpha.3"
REVISION = "841f76d3c51966375ebed9b25512ebce4ac02079"
SDK_DIGEST = "a063b9d48e18e9767b6340bef055d6243f34b5cd5ddef2563ecd0a89258e57f2"
BUDGET = RunBudget(max_model_steps=64, max_total_tokens=1_600_000)
SERVER = "gaia2"
SCHEDULE_TOOLS = {"schedule_create", "schedule_list", "schedule_view", "schedule_edit"}


def _save(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _public_tool(name: str) -> str:
    """Apply the upstream MCP client's 64-character public-name contract."""
    full = f"mcp__{SERVER}__{name}"
    normalized = re.sub(r"[^A-Za-z0-9_-]", "_", full)
    if normalized == full and len(full) <= 64:
        return full
    digest = sha256(f"{SERVER}\0{name}".encode()).hexdigest()[:12]
    return f"{normalized[:51]}_{digest}"


def _profile(out: Path, private: Path, endpoint: str, model: ModelSettings, headers: Mapping[str, str]) -> Path:
    # Reuse the same provider, per-turn usage hooks and MCP composition as
    # other paired runs. This SDK host runs locally with its own storage.
    tools = QuestionTools(SERVER, {}, "ARE application result")
    profile = write_harness_profile(private / "profile", 1, model, BUDGET, tools=tools, per_turn=True)
    rows = json.loads(profile.read_bytes())
    rows = [row for row in rows if row.get("id") != "tool-working-directory"]
    next(row for row in rows if row.get("id") == "sessions")["config"]["root"] = (out / "sessions").as_posix()
    plugins = rows[-1]["insert"]
    by_id = {row["id"]: row for row in plugins}
    client = by_id[f"{SERVER}-mcp"]["config"]
    client.update(url=endpoint, headers=dict(headers))
    budget = by_id["eval-budget"]
    budget["name"] = (profile.parent / "harness-budget.mjs").as_posix()
    budget["config"]["receipt"] = (out / "effective-budget.json").as_posix()
    # The schedule service, SDK activation dependency and clock are mounted
    # just as in the upstream sdk bundle. Its default JSON storage is local.
    plugins.extend([
        {"id": "storage", "name": "@deepseek-ai/dsh-storage"},
        {"id": "storage-json", "name": "@deepseek-ai/dsh-storage-json",
         "config": {"root": (out / "dsh-home/storages").as_posix()}},
        {"id": "storage-domain", "name": "@deepseek-ai/dsh-storage-domain", "config": {"backend": "json"}},
        {"id": "schedule", "name": "@deepseek-ai/dsh-schedule", "inject": ["sdkSessionActivation"]},
        {"id": "time-context", "name": "@deepseek-ai/dsh-time-context"},
        {"id": "tool-schedule", "name": "@deepseek-ai/dsh-tool-schedule"},
        {"id": "gaia-observer", "name": Path(__file__).with_name("harness-observer.mjs").as_posix(),
         "config": {"inventory": (out / "offered-tools.json").as_posix(), "events": (out / "events.jsonl").as_posix()}},
    ])
    _save(profile, rows)
    client.update(url="<isolated episode MCP>", headers={name: "<redacted>" for name in headers})
    _save(out / "profile.redacted.json", rows)
    return profile


class HarnessSession:
    def __init__(self, runtime, out: Path, expected: set[str], model: str):
        self.runtime = runtime
        self.out = out
        self.expected = expected
        self.model = model
        self.session_id = uuid4().hex
        self.message_id: str | None = None

    def submit(self, prompt: str) -> None:
        if self.message_id is not None:
            raise ValueError("A Gaia2 trial accepts one original user input")
        self.message_id = self.runtime.client.session_prompt(
            self.session_id, [{"type": "text", "text": prompt}], time_zone="UTC",
        )
        _save(self.out / "submission.json", {"session_id": self.session_id, "message_id": self.message_id,
                                              "prompt_sha256": sha256(prompt.encode()).hexdigest()})

    def collect(self) -> dict:
        from deepseek_harness.api import final_response, finish_reason

        sessions = defaultdict(list)
        log = self.out / "events.jsonl"
        if log.exists():
            for line in log.read_bytes().rpartition(b"\n")[0].splitlines():
                item = json.loads(line)
                sessions[item["session"]].append(item["event"])
        turns = []
        inventories = []
        routes = []
        schedule_deliveries = []
        for session_id, events in sessions.items():
            by_turn = defaultdict(list)
            for event in events:
                data = event["data"]
                if event["type"] == "request/header":
                    inventories.append({tool["name"] for tool in data["header"].get("tools", [])})
                    routes.append(data["header"]["config"])
                if event["type"] == "user/message" and data.get("source", {}).get("kind") == "schedule":
                    schedule_deliveries.append({"session_id": session_id, "time": event["time"], "turn": data.get("turn")})
                if "turn" in data:
                    by_turn[data["turn"]].append(event)
            for turn, records in by_turn.items():
                turns.append({"session_id": session_id, "turn": turn, "finish_reason": finish_reason(records),
                              "answer": final_response(records),
                              "model_steps": sum(row["type"] == "step/start" for row in records),
                              "reported_usage": [row["data"]["usage"] for row in records if "usage" in row["data"]],
                              "provider_replies": sum(row["type"] == "assistant/message" for row in records),
                              "tools_used": [row["data"]["name"] for row in records if row["type"] == "tool/call"]})
        aligned = bool(inventories) and all(items == self.expected for items in inventories)
        causes = []
        if not aligned:
            causes.append("request_tool_inventory")
        if not routes or any((r.get("model"), r.get("provider"), r.get("maxTokens"), r.get("reasoningEffort")) !=
                             (self.model, f"{SERVER}-model", OUTPUT_LIMIT, "medium") for r in routes):
            causes.append("request_model_or_sampling")
        if not any(turn["provider_replies"] for turn in turns):
            causes.append("no_model_reply")
        if any(turn["finish_reason"] in {"error", "aborted"} for turn in turns):
            causes.append("runtime_or_provider_failure")
        return {"session_id": self.session_id, "message_id": self.message_id, "turns": turns,
                "sessions": sorted(sessions), "request_header_count": len(inventories),
                "aligned_tools": aligned, "routes": routes, "schedule_deliveries": schedule_deliveries,
                "eligible": not causes, "ineligible_reasons": causes}


@contextmanager
def harness_session(out: Path, endpoint: str, tools: Collection[str], model_env: Path, *,
                    install: Path, sdk_source: Path, headers: Mapping[str, str] | None = None) -> Iterator[HarnessSession]:
    out = out.resolve()
    install = install.resolve()
    cli = install / "node_modules/@deepseek-ai/dsh"
    entry = cli / "lib/bin.js"
    node = install / "node_modules/node/bin" / ("node.exe" if os.name == "nt" else "node")
    if not node.is_file() or json.loads((cli / "package.json").read_bytes())["version"] != VERSION:
        raise RuntimeError(f"Expected the local Node runtime and @deepseek-ai/dsh@{VERSION}")
    sdk_source = sdk_source.resolve()
    package = sdk_source / "deepseek_harness"
    digest = sha256(b"".join(
        path.name.encode() + b"\x00" + path.read_bytes().replace(b"\r\n", b"\n") for path in sorted(package.glob("*.py"))
    )).hexdigest()
    if digest != SDK_DIGEST:
        raise ValueError(f"Expected DeepSeek Python SDK from {REVISION}")
    sys.path.insert(0, str(sdk_source))
    from deepseek_harness import DeepSeekHarness

    if Path(sys.modules["deepseek_harness"].__file__).resolve().parent != package:
        raise RuntimeError("Another DeepSeek SDK was already loaded")
    values = dotenv_values(model_env)
    model = ModelSettings.from_env(values)
    key = values.get("STRUCTURED_API_KEY")
    if not key:
        raise ValueError("Missing STRUCTURED_API_KEY")
    workspace = out / "workspace"
    workspace.mkdir()
    expected = SCHEDULE_TOOLS | {_public_tool(name) for name in tools}
    _save(out / "identity.json", {"version": VERSION, "release_revision": REVISION, "sdk_digest": digest,
          "entry_sha256": file_hash(entry), "lock_sha256": file_hash(install / "package-lock.json"),
          "node_version": json.loads((install / "node_modules/node/package.json").read_bytes())["version"],
          "profile": "sdk-minimal", "model": model.model, "provider": model.base_url,
          "budget_per_turn": {**BUDGET.model_dump(), "output_tokens": OUTPUT_LIMIT,
                              "tool_calls": None, "tool_concurrency": 1},
          "schedule_existing_session": True, "schedule_create_new_session": False})
    with TemporaryDirectory() as tmp:
        profile = _profile(out, Path(tmp), endpoint, model, headers or {})
        runtime = DeepSeekHarness(cwd=str(workspace), runtime_cwd=str(workspace),
            _launch_args=(str(node), str(entry), "--profile", "sdk-minimal", "--patch", str(profile)),
            provider=f"{SERVER}-model", model=model.model, reasoning_effort="medium", max_tokens=OUTPUT_LIMIT,
            env={KEY_ENV: key, "DSH_HOME": str(out / "dsh-home"), "DSH_TELEMETRY_DISABLED": "1"},
            initialize_timeout_seconds=75, request_timeout_seconds=60, shutdown_timeout_seconds=10)
        try:
            runtime.start()
            end = monotonic() + 30
            inventory = out / "offered-tools.json"
            while not (inventory.exists() and set(json.loads(inventory.read_bytes())) == expected):
                if monotonic() >= end:
                    offered = set(json.loads(inventory.read_bytes())) if inventory.exists() else set()
                    _save(out / "inventory-difference.json", {"missing": sorted(expected - offered),
                                                              "extra": sorted(offered - expected)})
                    raise RuntimeError("DeepSeek did not offer the expected Gaia2 and schedule tools")
                sleep(0.1)
            effective = RunBudget.model_validate_json((out / "effective-budget.json").read_bytes())
            if effective != BUDGET:
                raise ValueError("DeepSeek effective per-turn budget differs from plan")
            yield HarnessSession(runtime, out, expected, model.model)
        finally:
            runtime.close()
