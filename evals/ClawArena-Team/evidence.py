"""Project observed events into the JSONL read by upstream checkers. Raw records stay alongside."""

import json
import re
from collections import Counter


def child_activations(trace):
    for item in trace["inputs"]:
        if item.get("capability_id") not in {"start_agent", "send_to_agent"} or item.get("status") != "succeeded":
            continue
        data = item["payload"].get("data")
        if isinstance(data, dict) and data.get("status") == "accepted":
            yield data["activation_ref"]["id"], data["child_ref"]


def sdk_events(directory):
    # The receiving session records the actual parent-to-child message, including grants.
    relays = {}
    with (directory / "sdk.jsonl").open(encoding="utf-8") as raw:
        for line in raw:
            payload = json.loads(line)["payload"]
            event = payload.get("event", {})
            data = event.get("data", {})
            if (
                event.get("type") == "user/message"
                and data.get("source", {}).get("kind") == "agent-message"
            ):
                relays.setdefault(
                    (data["source"]["senderSessionId"], payload["sessionId"]),
                    data["content"],
                )
    for line in (directory / "sdk.jsonl").open(encoding="utf-8"):
        notification = json.loads(line)
        method, payload = notification["method"], notification["payload"]
        if method == "subagent.started":
            parent, child = payload["parentSessionId"], payload["childSessionId"]
            yield parent, "start", child, relays.get((parent, child), []), None
        if method != "session.event":
            continue
        actor, event = payload["sessionId"], payload["event"]
        kind, data = event["type"], event["data"]
        if kind == "tool/call":
            args = data["arguments"]
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    pass  # Preserve malformed native arguments in the evidence.
            yield (
                actor,
                "call",
                data["name"],
                args,
                data["callId"],
            )
        elif kind == "tool/result":
            msg = data["message"]
            yield (
                actor,
                "result",
                msg.get("toolName"),
                msg["content"],
                msg["toolCallId"],
            )
        elif (
            kind == "user/message"
            and data.get("source", {}).get("kind") == "agent-message"
        ):
            yield (
                actor,
                "relay",
                data["source"]["senderSessionId"],
                "\n".join(b["text"] for b in data["content"] if b["type"] == "text"),
                data.get("id"),
            )
        elif kind == "assistant/message":
            body = "\n".join(
                block["text"]
                for block in data["message"]["content"]
                if block["type"] == "text"
            )
            if body:
                yield actor, "assistant", "", body, None


def personal_events(directory):
    # Runtime gateway audit includes the real principal, session, tool arguments and receipt.
    ids = {p.name.split(".")[0] for p in directory.glob("*.trace.json")}
    traces = [json.loads(p.read_bytes()) for p in directory.glob("*.trace.json")]
    children = {child for trace in traces for _, child in child_activations(trace)}
    for line in (directory.parent / "web.log").open(encoding="utf-8", errors="replace"):
        if " | tool.audit | " not in line:
            continue
        row = json.loads(line.split(" | tool.audit | ", 1)[1])
        if row["turn_id"] not in ids:
            continue
        actor, name, args, key = (
            row["session_id"],
            row["tool_name"],
            row["input"],
            row["tool_call_id"],
        )
        yield actor, "call", name, args, key
        output = row["output"]
        data = output.get("data")
        if (
            name in ("start_agent", "send_to_agent")
            and isinstance(data, dict)
            and data.get("child_ref") in children
        ):
            child = data["child_ref"]
            if name == "start_agent":
                yield actor, "start", child, args, key
            yield child, "relay", actor, args.get("task", args.get("message", "")), key
        yield actor, "result", name, output, key
    for trace in traces:
        if (trace.get("input_source") or {}).get("kind") == "delegated" and trace.get(
            "final_message"
        ):
            content = "\n".join(
                s["text"] for s in trace["final_message"]["segments"] if "text" in s
            )
            yield trace["session_id"], "assistant", "", content, None


def append_sessions(sessions, root, directory, prompt, delivery, files, created):
    def emit(actor, role, content="", **extra):
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+", actor):
            raise ValueError("Invalid native session identity")
        path = sessions / (
            "main.jsonl" if actor == root else f"sub_{actor}_{actor}.jsonl"
        )
        with path.open("a", encoding="utf-8") as log:
            if log.tell() == 0:
                print(
                    json.dumps(
                        {
                            "type": "system_meta",
                            "owner": "main" if actor == root else actor,
                        }
                    ),
                    file=log,
                )
            print(
                json.dumps(
                    {"role": role, "content": content, **extra}, ensure_ascii=False
                ),
                file=log,
            )

    def call(actor, name, args, key):
        emit(
            actor,
            "assistant",
            tool_calls=[{"name": name, "arguments": args, "id": key}],
        )

    sdk = (directory / "sdk.jsonl").exists()
    events = sdk_events(directory) if sdk else personal_events(directory)
    root_calls = Counter()
    starts = 0
    emit(root, "user", prompt, is_real_user_question=True)
    for actor, kind, name, args, key in events:
        if kind == "start":
            starts += 1
            if name in created:
                continue
            created.add(name)
            paths = sorted(
                {
                    p
                    for grant, (_, scope) in files.grants.items()
                    if grant in json.dumps(args)
                    for p in scope
                }
            )
            call(
                actor,
                "CreateSubagent",
                {"name": name, "accessible_paths": paths},
                name + "-create",
            )
            emit(
                actor,
                "tool_result",
                "subagent_id=" + name,
                tool_call_id=name + "-create",
            )
        elif kind == "call":
            call(actor, name, args, key)
            if actor == root:
                root_calls[name] += 1
        elif kind == "result":
            emit(
                actor,
                "tool_result",
                json.dumps(args, ensure_ascii=False),
                tool_call_id=key,
            )
        elif kind == "relay":
            emit(actor, "user", args)
            if actor != root and name == root:
                call(
                    name,
                    "RunSubagent",
                    {"subagent_id": actor, "session_id": actor, "prompt": args},
                    key,
                )
        elif kind == "assistant":
            emit(actor, "assistant", args)
    if not sdk:
        emit(root, "assistant", delivery["answer"])
    if sdk:
        children = sorted(delivery["children"])
    else:
        starts = len(delivery["children"])
        children = sorted(set(delivery["children"].values()))
    return {
        "root_tool_calls": dict(root_calls),
        "child_sessions": children,
        "activation_count": starts,
    }
