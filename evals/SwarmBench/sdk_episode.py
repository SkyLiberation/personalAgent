"""Run inside the isolated Linux workspace using the upstream Python SDK."""

import json
import os
from pathlib import Path
import signal
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from deepseek_harness import DeepSeekHarness
from pydantic import BaseModel, ConfigDict


class SessionWaitResponse(BaseModel):
    """The public session/wait response is an empty object."""

    model_config = ConfigDict(extra="forbid")


def collect_tree(client, root: str, prompt: str, timeout: int, events, children):
    answer = ""
    reason = None

    def record(notification):
        nonlocal answer, reason
        payload = notification.payload
        if notification.method == "session.event":
            session, event = payload["sessionId"], payload["event"]
            events.write(json.dumps({"session": session, "event": event}) + "\n")
            if session != root:
                return
            if event["type"] == "turn/start":
                answer, reason = "", None
            elif event["type"] == "assistant/message":
                content = event["data"]["message"]["content"]
                answer = "".join(
                    part["text"] for part in content if part["type"] == "text"
                )
            elif event["type"] == "turn/end":
                reason = event["data"]["reason"]["kind"]
        elif notification.method in {"subagent.started", "subagent.finished"}:
            row = {
                "kind": "start" if notification.method == "subagent.started" else "end",
                "id": payload["childSessionId"],
                "parent": payload["parentSessionId"],
                "stop_reason": payload.get("stopReason"),
            }
            children.write(json.dumps(row) + "\n")

    with client.subscribe_session_notifications(root) as feed:
        message_id = client.session_prompt(
            root,
            [{"type": "text", "text": prompt}],
            notification_subscription=feed,
            on_notification=record,
        )
        client.request(
            "session/wait",
            {"sessionId": root},
            response_model=SessionWaitResponse,
            timeout_seconds=timeout,
            notification_subscription=feed,
            on_notification=record,
        )
    return {
        "message_id": message_id,
        "tree_wait_completed": True,
        "finish_reason": reason,
        "answer": answer,
    }


def deadline_elapsed(_signal, _frame):
    raise TimeoutError("Batch Download episode deadline elapsed")


def main():
    config = Path("/config")
    request = json.loads((config / "request.json").read_bytes())
    token = sys.stdin.buffer.read()
    if not token:
        raise ValueError("Missing tool bridge credential")
    result = {"finish_reason": "startup_error", "answer": "", "wall_seconds": None}
    direct_request = Request(
        request["environment_endpoint"] + "/list_local_files", data=b"{}"
    )
    try:
        with urlopen(direct_request, timeout=8):
            raise RuntimeError("Tool bridge accepted an unauthorized request")
    except HTTPError as exc:
        if exc.code != 403:
            raise
        result["unauthenticated_bridge_status"] = exc.code
        Path("/records/bridge-check.json").write_text(
            json.dumps({"unauthenticated_bridge_status": exc.code}), encoding="utf-8"
        )
    harness = DeepSeekHarness(
        dsh_bin="/opt/dsh/node_modules/.bin/dsh",
        dsh_home="/tmp/dsh-home",
        patches=(str(config / "cordis.json"),),
        cwd="/workspace",
        runtime_cwd="/workspace",
        provider=request["provider"],
        model=request["model"],
        reasoning_effort="medium",
        max_tokens=request["max_output_tokens"],
    )
    if harness.config.profile != "sdk":
        raise ValueError("Expected the upstream default SDK profile")
    # The native credential provider reads this once, before any Agent starts.
    credential = Path(harness.config.dsh_home) / ".credentials.yaml"
    credential.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(
        os.open(credential, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
    ) as stream:
        json.dump(
            {"version": 1, "refs": {"SWARMBENCH_TOKEN": token.decode("ascii")}}, stream
        )
    try:
        with harness:
            credential.unlink()
            started = time.monotonic()
            signal.signal(signal.SIGALRM, deadline_elapsed)
            signal.alarm(request["timeout_seconds"])
            try:
                with (
                    Path("/records/events.jsonl").open(
                        "w", encoding="utf-8", buffering=1
                    ) as events,
                    Path("/records/children.jsonl").open(
                        "w", encoding="utf-8", buffering=1
                    ) as children,
                ):
                    result.update(
                        collect_tree(
                            harness.client,
                            request["session_id"],
                            request["prompt"],
                            request["timeout_seconds"],
                            events,
                            children,
                        )
                    )
            except TimeoutError:
                result["finish_reason"] = "timeout"
            except Exception:
                result["finish_reason"] = "runtime_error"
                raise
            finally:
                signal.alarm(0)
                result["wall_seconds"] = round(time.monotonic() - started, 3)
    finally:
        credential.unlink(missing_ok=True)
        Path("/records/sdk-result.json").write_text(
            json.dumps(result), encoding="utf-8"
        )


if __name__ == "__main__":
    main()
