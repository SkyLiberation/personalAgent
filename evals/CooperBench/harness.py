"""通过原生 SDK 运行一个团队并从真实会话事件还原任务板。"""

from collections import Counter
import json
from pathlib import Path
import shutil
import subprocess
from threading import Timer
from time import monotonic
from uuid import uuid4

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict

from evals.deepseek_runtime import native_runtime
from evals.longDS.run_longds_harness import write_record
from evals.mcp_harness_profile import ModelSettings, OUTPUT_LIMIT, model_provider
from evals.SwarmBench.run import DSH, HARNESS, SDK_VERSION
from .profile import TIMEOUT, limits

HERE = Path(__file__).parent


class SessionWaitResponse(BaseModel):
    """The SDK session/wait result is an empty JSON object."""

    model_config = ConfigDict(extra="forbid")


def run_until_idle(client, root, prompt, out, deadline, team: bool):
    from deepseek_harness.api import final_response, finish_reason

    root_events = []
    with (out / "sdk.jsonl").open("w", encoding="utf-8", buffering=1) as log, \
            client.subscribe_session_notifications(root) as feed:
        def record(note):
            log.write(json.dumps({"method": note.method, "payload": note.payload}, ensure_ascii=False) + "\n")
            if note.method != "session.event":
                return
            event = note.payload["event"]
            if event["type"] == "request/header":
                names = {tool["name"] for tool in event["data"]["header"]["tools"]}
                board = {"team_task_create", "team_task_update", "team_task_get", "team_task_list"}
                if team and not board.issubset(names):
                    raise RuntimeError("模型实发请求缺少原生任务板工具")
                if not team and board & names:
                    raise RuntimeError("普通 subagent 臂的模型请求出现了任务板工具")
            if note.payload["sessionId"] == root and event["type"] in {"turn/end", "assistant/message"}:
                root_events.append(event)

        message_id = client.session_prompt(root, [{"type": "text", "text": prompt}],
                                           notification_subscription=feed, on_notification=record)
        response = client.request("session/wait", {"sessionId": root}, response_model=SessionWaitResponse,
                                  timeout_seconds=max(0, deadline - monotonic()),
                                  notification_subscription=feed, on_notification=record)
        write_record(out / "session-wait.json", {"session_id": root, "message_id": message_id,
                                                  "response": response.model_dump()})
    return {"finish_reason": finish_reason(root_events), "answer": final_response(root_events)}


def team_trace(stream: Path, root: str):
    updates = []
    calls = Counter()
    children = {}
    latest = {}
    for line in stream.open(encoding="utf-8"):
        row = json.loads(line)
        payload = row["payload"]
        if row["method"] == "subagent.started":
            children[payload["childSessionId"]] = payload["parentSessionId"]
        if row["method"] != "session.event":
            continue
        event = payload["event"]
        data = event["data"]
        if event["type"] == "tool/call":
            calls[data["name"]] += 1
        if event["type"] == "team/task" and payload["sessionId"] == root:
            task = data["task"]
            updates.append({"time": event["time"], **task})
            latest[task["id"]] = task
    return {"root": root, "children": children, "tool_calls": dict(calls),
            "task_history": updates, "final_tasks": list(latest.values())}


def run_team(out: Path, prompt: str, image: str, env_file: Path, url: str, token: str, seal, team: bool = True):
    revision = subprocess.check_output(["git", "-C", HARNESS, "rev-parse", "HEAD"], text=True).strip()
    if revision != DSH:
        raise ValueError(f"SDK 源码版本不匹配 {revision}")
    values = dotenv_values(env_file)
    model = ModelSettings.from_env(values)
    profile = out / "profile"
    profile.mkdir()
    shutil.copy(HERE / "environment.mjs", profile)
    shutil.copy(HERE / "team-budget.mjs", profile)
    config = profile / "cordis.json"
    write_record(config, [
        {"id": "llm-pi-ai", "config": {"providers": {"cooper": model_provider(model)}}},
        {"insert": [
            {"id": "cooper-work", "name": "/dsh-config/environment.mjs", "config": {"url": url, "team": team}},
            {"id": "cooper-budget", "name": "/dsh-config/team-budget.mjs", "config": {
                **limits(),
                "receipt": "/dsh-records/budget.json"}},
        ]},
    ])
    root = "cooper-" + uuid4().hex
    write_record(out / "identity.json", {"root": root, "model": model.model, "revision": revision, "team": team})
    secret = profile / "bridge.secret"
    secret.write_text(token, encoding="ascii")
    try:
        with native_runtime(out, config, HARNESS / "python/sdk/src", image=image,
                            workspace="/workspace", mounts=(), provider="cooper", model=model.model,
                            provider_key=values["STRUCTURED_API_KEY"], output_limit=OUTPUT_LIMIT,
                            timeout=TIMEOUT, memory_mb=2048, profile_name="sdk",
                            expected_version=SDK_VERSION) as (runtime, container):
            secret.unlink()
            deadline = monotonic() + TIMEOUT
            guard = Timer(TIMEOUT, subprocess.run, args=(["docker", "kill", container],),
                          kwargs={"capture_output": True, "timeout": 20})
            guard.start()
            try:
                delivery = run_until_idle(runtime.client, root, prompt, out, deadline, team)
            except Exception:
                if monotonic() < deadline:
                    raise
                delivery = {"finish_reason": "timeout", "answer": ""}
            finally:
                guard.cancel()
                guard.join()
            seal(delivery)
    finally:
        secret.unlink(missing_ok=True)
        if (out / "sdk.jsonl").exists():
            write_record(out / "team.json", team_trace(out / "sdk.jsonl", root))
