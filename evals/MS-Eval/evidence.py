"""Cross-check model-selected roles against the persisted native DSH session tree."""

from collections import Counter
import json
from pathlib import Path
import tarfile

from personal_agent.kernel.config_models import MCPServerConfig

from .presets import CONTROLS, NATIVE_TOOLS, ROSTER, Role


ARTIFACTS = ("Survey_Data.xlsx", "NLP_Survey.pptx")


def has_output(directory: Path, name: str) -> bool:
    with tarfile.open(directory / "workspace.tar", "r|") as archive:
        return any(item.isfile() and item.name.removeprefix("./") == name for item in archive)


def model_steps(out: Path) -> int:
    """Count native step starts across the tree, including interrupted sessions."""
    steps = 0
    for path in (out / "runtime-records/sessions").rglob("session*.jsonl"):
        with path.open(encoding="utf-8") as stream:
            steps += sum(json.loads(line)["type"] == "step/start" for line in stream)
    return steps


def _sessions(out: Path) -> dict:
    tree = {}
    for path in (out / "runtime-records/sessions").rglob("session*.jsonl"):
        with path.open(encoding="utf-8") as stream:
            header = json.loads(next(stream))
            if header["id"] in tree:
                raise ValueError("Duplicate session log")
            tree[header["id"]] = header, [json.loads(line) for line in stream]
    return tree


def _successful(data: dict) -> bool:
    message = data["message"]
    if message.get("isError") is not False:
        return False
    for item in message["content"]:
        try:
            payload = json.loads(item.get("text", ""))
        except ValueError:
            continue
        if isinstance(payload, dict) and (payload.get("error") or payload.get("success") is False):
            return False
    return True


def _assignments(events: list[dict]) -> dict:
    names = {}
    calls = {}
    assignments = {}
    for event in events:
        kind, data = event["type"], event["data"]
        if kind == "subagent/catalog":
            names[data["name"]] = data["childId"]
        if kind == "tool/call" and data["name"] == "subagent":
            calls[data["callId"]] = json.loads(data["arguments"])
        if kind == "tool/result" and _successful(data):
            call = calls.get(data["message"]["toolCallId"])
            if call:
                assignments[data["meta"]["name"]] = call["agent_preset"]
    return {names[name]: preset for name, preset in assignments.items()}


def audit(out: Path, root: str, config: MCPServerConfig, roster: tuple[Role, ...]) -> dict:
    tree = _sessions(out)
    parent = tree[root][1]
    selected = _assignments(parent)
    queries = []
    notices = {
        source["senderSessionId"]: source["stopReason"]
        for event in parent if event["type"] == "user/message"
        if (source := event["data"].get("source", {})).get("kind") == "subagent-settled"
    }
    profiles = {role.name: role for role in roster}
    prefix = f"mcp__{config.server_id}__"
    lead = set(CONTROLS) | NATIVE_TOOLS | {prefix + tool.remote_name for tool in config.tools}
    sessions = {}
    calls = Counter()
    for sid, (header, events) in tree.items():
        preset = header.get("agentPreset")
        if sid == root:
            expected = lead
            bound = not header.get("parentSession")
        else:
            expected = set(profiles[preset].tools)
            bound = (header.get("parentSession") == root and header.get("origin") == "subagent"
                     and selected.get(sid) == preset
                     and any(e["type"] == "agent-preset/selected" and e["data"]["agentPreset"] == preset
                             for e in events))
        headers = [e["data"]["header"]["tools"] for e in events if e["type"] == "request/header"]
        inventory_ok = bool(headers) and all({t["name"] for t in tools} == expected for tools in headers)
        if sid == root:
            inventory_ok &= all(
                t["parameters"]["properties"].get("agent_preset", {}).get("enum") == list(ROSTER)
                for tools in headers for t in tools if t["name"] == "subagent"
            )
        prompts = ["".join(part.get("text", "") for part in e["data"]["message"]["content"])
                   for e in events if e["type"] == "system/message"]
        required = list(ROSTER) if sid == root else [profiles[preset].persona]
        context_ok = bool(prompts) and all(all(text in prompt for text in required) for prompt in prompts)
        results = {e["data"]["message"]["toolCallId"]: e["data"] for e in events if e["type"] == "tool/result"}
        for event in events:
            if event["type"] != "tool/call":
                continue
            call = event["data"]
            result = results.get(call["callId"])
            success = result is not None and _successful(result)
            if call["name"] == "list_agents":
                queries.append(success)
            if success and call["name"] not in expected:
                inventory_ok = False
            if success:
                calls[call["name"]] += 1
        sessions[sid] = {"preset": preset, "binding": bound, "tools": inventory_ok, "context": context_ok,
                         "headers": len(headers), "settled": notices.get(sid) == "completed"}
    aligned = all(s["binding"] and s["tools"] and s["context"] for s in sessions.values())
    routing = aligned and bool(selected) and selected.keys() == tree.keys() - {root}
    verified = routing and all(sessions[sid]["settled"] for sid in selected)
    return {"root": root, "sessions": sessions, "selected": selected, "successful_tools": dict(calls),
            "list_agents_success": queries, "preset_selection_verified": routing,
            "aligned_tools": aligned, "delegation_verified": verified}
