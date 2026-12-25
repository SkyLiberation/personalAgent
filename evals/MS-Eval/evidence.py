"""Cross-check model-selected roles against the persisted native DSH session tree."""

from collections import Counter
import json
from pathlib import Path
import tarfile
import re

from personal_agent.kernel.config_models import MCPServerConfig

from .presets import CONTROLS, NATIVE_TOOLS, ROSTER, Role


ARTIFACTS = ("Survey_Data.xlsx", "NLP_Survey.pptx")


def has_output(directory: Path, name: str) -> bool:
    with tarfile.open(directory / "workspace.tar", "r|") as archive:
        return any(
            item.isfile() and item.name.removeprefix("./") == name for item in archive
        )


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


def successful(message: dict) -> bool:
    if message.get("isError") is not False:
        return False
    for item in message["content"]:
        try:
            payload = json.loads(item.get("text", ""))
        except ValueError:
            continue
        if isinstance(payload, dict) and (
            payload.get("error") or payload.get("success") is False
        ):
            return False
    return True


def _bindings(prompt: str) -> dict[str, str]:
    """Parse DSH's generated TypeScript declarations, not the persona's tool list."""
    block = prompt.partition("interface ToolArgsMap {")[2].partition("\n}")[0]
    fields = list(
        re.finditer(r'^  ("(?:[^"\\]|\\.)+"|[A-Za-z_$][\w$]*): ', block, re.M)
    )
    return {
        (json.loads(m[1]) if m[1].startswith('"') else m[1]): block[
            m.end() : fields[i + 1].start() if i + 1 < len(fields) else len(block)
        ]
        for i, m in enumerate(fields)
    }


def dispatches(events: list[dict]) -> list[dict]:
    """Pair host events in session order. No inference from model code or stdout."""
    programs = set()
    starts = {}
    seen = set()
    calls = []
    for event in events:
        kind, data = event["type"], event["data"]
        if kind == "tool/call" and data["name"] == "run_code":
            programs.add(data["callId"])
        elif kind == "tool/ptc-dispatch-start":
            key = data["subCallId"]
            if (
                key in seen
                or data["parentCallId"] not in programs
                or data["rootCallId"] != data["parentCallId"]
            ):
                raise ValueError("Duplicate or unbound PTC dispatch")
            seen.add(key)
            starts[key] = data
        elif kind == "tool/ptc-dispatch":
            start = starts.pop(data["subCallId"], None)
            if not start or any(
                start[k] != data[k]
                for k in ("name", "arguments", "rootCallId", "parentCallId")
            ):
                raise ValueError("Unmatched PTC result")
            calls.append(data)
    if starts:
        raise ValueError("Incomplete PTC dispatch log")
    return calls


def _assignments(events: list[dict], calls: list[dict]) -> dict:
    catalog = {
        e["data"]["name"]: e["data"]["childId"]
        for e in events
        if e["type"] == "subagent/catalog"
    }
    selected = {}
    for call in calls:
        if call["name"] != "subagent" or call["isError"]:
            continue
        name = call["meta"]["name"]
        child = catalog[name]
        preset = call["arguments"]["agent_preset"]
        if selected.setdefault(child, preset) != preset:
            raise ValueError("Conflicting DSH child presets")
    return selected


def audit(
    out: Path, root: str, config: MCPServerConfig, roster: tuple[Role, ...]
) -> dict:
    tree = _sessions(out)
    parent = tree[root][1]
    nested = {sid: dispatches(events) for sid, (_, events) in tree.items()}
    selected = _assignments(parent, nested[root])
    queries = []
    notices = {
        source["senderSessionId"]: source["stopReason"]
        for event in parent
        if event["type"] == "user/message"
        if (source := event["data"].get("source", {})).get("kind") == "subagent-settled"
    }
    profiles = {role.name: role for role in roster}
    prefix = f"mcp__{config.server_id}__"
    lead = (
        set(CONTROLS)
        | NATIVE_TOOLS
        | {prefix + tool.remote_name for tool in config.tools}
    )
    sessions = {}
    calls = Counter()
    for sid, (header, events) in tree.items():
        preset = header.get("agentPreset")
        if sid == root:
            expected = lead
            bound = not header.get("parentSession")
        else:
            expected = set(profiles[preset].tools)
            bound = (
                header.get("parentSession") == root
                and header.get("origin") == "subagent"
                and selected.get(sid) == preset
                and any(
                    e["type"] == "agent-preset/selected"
                    and e["data"]["agentPreset"] == preset
                    for e in events
                )
            )
        headers = [
            e["data"]["header"]["tools"]
            for e in events
            if e["type"] == "request/header"
        ]
        inventory_ok = bool(headers) and all(
            [t["name"] for t in tools] == ["run_code"] for tools in headers
        )
        prompts = [
            "".join(part.get("text", "") for part in e["data"]["message"]["content"])
            for e in events
            if e["type"] == "system/message"
        ]
        required = list(ROSTER) if sid == root else [profiles[preset].persona]
        context_ok = bool(prompts) and all(
            all(text in prompt for text in required) for prompt in prompts
        )
        for prompt in prompts:
            declared = _bindings(prompt)
            inventory_ok &= set(declared) == expected
            if sid == root:
                choices = (
                    declared.get("subagent", "")
                    .partition("agent_preset")[2]
                    .partition(";")[0]
                )
                inventory_ok &= all(json.dumps(role) in choices for role in ROSTER)
        for call in nested[sid]:
            success = successful(call)
            if call["name"] == "list_agents":
                queries.append(success)
            if success:
                inventory_ok &= call["name"] in expected
                calls[call["name"]] += 1
        sessions[sid] = {
            "preset": preset,
            "binding": bound,
            "tools": inventory_ok,
            "context": context_ok,
            "headers": len(headers),
            "dispatches": len(nested[sid]),
            "settled": notices.get(sid) == "completed",
        }
    aligned = all(
        s["binding"] and s["tools"] and s["context"] for s in sessions.values()
    )
    routing = aligned and bool(selected) and selected.keys() == tree.keys() - {root}
    verified = routing and all(sessions[sid]["settled"] for sid in selected)
    return {
        "root": root,
        "sessions": sessions,
        "selected": selected,
        "successful_tools": dict(calls),
        "list_agents_success": queries,
        "preset_selection_verified": routing,
        "aligned_tools": aligned and selected.keys() == tree.keys() - {root},
        "delegation_verified": verified,
    }
