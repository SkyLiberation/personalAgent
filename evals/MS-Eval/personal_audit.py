"""Reconcile accepted child sessions with archived Web traces and physical model requests."""

from collections import Counter
import json
import re
from pathlib import Path, PurePosixPath

from personal_agent.application.conversation.file_tools import role_file_tools
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.llm_schemas import model_tool_wire_name
from personal_agent.plugins.execution.ptc.audit import DispatchJournal, DispatchResult, DispatchStart, ProgramIdentity
from personal_agent.plugins.session.session_persistence_jsonl.infra.reader import JsonlSessionReader

from .evidence import ARTIFACTS, has_output
from personal_agent.plugins.subagent.dynamic_role.instructions import ROLE_CONTEXT_TEXT


def usage(directory: Path) -> Counter:
    counts = Counter()
    for path in (directory / "sdk").glob("*.candidate.response.json"):
        data = (json.loads(path.read_bytes()).get("response") or {}).get("usage")
        if not data:
            counts["unknown"] += 1
            continue
        counts["input"] += data["prompt_tokens"]
        counts["output"] += data["completion_tokens"]
        cached = (data.get("prompt_tokens_details") or {}).get("cached_tokens")
        if cached is None:
            counts["cache_unknown"] += 1
        else:
            counts["cached"] += cached
    return counts


def _turns(directory: Path, exclude_session: str | None):
    reader = JsonlSessionReader(directory / "product-data/conversation_journal")
    for trace in reader.traces(exclude_session=exclude_session):
        yield trace.model_dump(mode="json")


def _catalog(request: dict) -> set[str]:
    entries = [t["function"]["name"] for t in request.get("tools", [])]
    if not entries:
        return set()
    system = request["messages"][0]
    if entries != ["run_code"] or system["role"] != "system":
        raise ValueError("Expected a single PTC entry and a system message")
    sdk = system["content"].rpartition("interface ToolOutputMap {")[2].partition("\n}")[0]
    names = re.findall(r'^  "([a-zA-Z0-9_-]+)": ', sdk, re.MULTILINE)
    if not names or len(set(names)) != len(names) or "tool_start_agent" in names:
        raise ValueError("Invalid PTC SDK tool inventory")
    return set(names)


def _role_entries(tools: set[str]) -> set[str]:
    entries = set()
    for name in tools:
        if name == "write_artifact":
            entries.update(("tool_create_artifact", "tool_edit"))
        elif name == "workspace_write":
            entries.add("tool_write")
        elif name == "workspace_edit":
            entries.add("tool_edit")
        else:
            entries.add(name if name.startswith("mcp__") else model_tool_wire_name("tool_" + name))
    return entries


def _wire(sdk: Path) -> dict[str, Path]:
    requests = {}
    for path in sdk.glob("*.http.response.json"):
        entry = json.loads(path.read_bytes())
        attempt = (entry.get("transport") or {}).get("attempt_id")
        if attempt and entry.get("status_code") == 200:
            if attempt in requests:
                raise ValueError("Ambiguous successful model request")
            requests[attempt] = sdk / (entry["send_id"] + ".http.request.json")
    return requests


def _programs(turn: dict, wire: dict, role: dict | None, required: set[str]):
    """Match the provider call to its exact decoded attempt, never the next request's SDK."""
    allowed = context = None
    if role is not None:
        actual = tuple(turn["agent_binding"]["tools"]["allow"])
        if set(role_file_tools(actual)) != set(role["tools"]):
            raise ValueError("Child tool binding differs from accepted role")
        allowed = _role_entries(set(role["tools"]))
        context = ROLE_CONTEXT_TEXT.render(persona=json.dumps(role["persona"], ensure_ascii=False))
    requests = 0
    programs = {}
    rejected = {(item["action_id"], item["action_name"]) for item in turn["inputs"]
                if item["kind"] == "decision_feedback" and item["reason_code"] == "provider_action_unknown"}
    for decision in turn["model_decisions"]:
        declared = None
        for attempt in decision["attempts"]:
            path = wire.get(attempt["attempt_id"])
            if not path:
                if attempt["decode_status"] == "decoded":
                    raise ValueError("Missing decoded model request")
                continue
            request = json.loads(path.read_bytes())
            tools = _catalog(request)
            if allowed is not None:
                if not tools <= allowed or not any(m["role"] == "user" and context in m["content"]
                                                   for m in request["messages"]):
                    raise ValueError("Child SDK or persona differs from accepted role")
            elif not requests and not required <= tools:
                raise ValueError("Missing root PTC declarations")
            requests += 1
            if attempt["decode_status"] == "decoded":
                declared = tools
        for call in (decision.get("assistant") or {}).get("payload", {}).get("tool_calls") or []:
            name = call["function"]["name"]
            if (call["id"], name) in rejected:
                continue
            if name != "run_code" or not declared:
                raise ValueError("Missing PTC program binding")
            identity = ProgramIdentity(
                principal_digest=canonical_digest(turn["principal"]), session_id=turn["session_id"],
                turn_id=turn["turn_id"], invocation_id=decision["invocation_id"], parent_call_id=call["id"])
            programs[identity] = declared
    return programs, requests


def _dispatches(directory: Path, programs: dict, logs: set[Path]):
    journal = DispatchJournal(directory / "product-data/ptc_dispatches")
    for program in programs:
        path = journal.path(program)
        if path not in logs:
            continue
        logs.remove(path)
        start = None
        seen = set()
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if start is None:
                    start = DispatchStart.model_validate_json(line)
                    if (start.program != program
                            or start.sub_call_id in seen):
                        raise ValueError("Unbound or duplicate PTC dispatch")
                    seen.add(start.sub_call_id)
                    continue
                result = DispatchResult.model_validate_json(line)
                if start.sub_call_id != result.sub_call_id:
                    raise ValueError("Mismatched PTC result")
                if start.name not in programs[start.program] and result.status != "rejected":
                    raise ValueError("Dispatch outside the program SDK")
                yield start, result
                start = None
        if start is not None or not seen:
            raise ValueError("Incomplete PTC dispatch log")


def _record_write(call: DispatchStart, result: DispatchResult, writes: dict) -> None:
    name = call.name.removeprefix("mcp__mseval__")
    if name == "pptx_save_presentation" or (
        name.startswith("excel_") and not name.startswith(("excel_read_", "excel_get_", "excel_list_"))
    ):
        target = PurePosixPath(call.arguments.get("filepath") or call.arguments.get("file_path") or "").name
        if target in writes:
            writes[target].append((call.program.session_id, result.status == "succeeded"))


def audit(directory: Path, *, required: set[str] | None = None, paper: bool = False) -> dict:
    required = required or set()
    trace = directory / "turn-trace.json"
    if trace.exists():
        parent = json.loads(trace.read_bytes())
        children = _turns(directory, parent["session_id"])
    elif (directory / "request.json").exists():
        # Technical interruptions may lose the HTTP trace. Recover observed work only, never a score.
        session = json.loads((directory / "request.json").read_bytes())["session_id"]
        turns = list(_turns(directory, None))
        parent = next((turn for turn in turns if turn["session_id"] == session), None)
        if parent is None:
            return {}
        children = (turn for turn in turns if turn["session_id"] != session)
    else:
        return {}
    wire = _wire(directory / "sdk")
    allowed, root_requests = _programs(parent, wire, None, required)
    if not root_requests:
        raise ValueError("Missing root model requests")
    logs = set((directory / "product-data/ptc_dispatches").glob("*.jsonl"))
    writes = {name: [] for name in ARTIFACTS} if paper else {}
    roles = {}
    activations = set()
    returned = {n["work"]["id"] for item in parent["inputs"]
                if (n := item.get("deferred_notice")) and n["status"] == "succeeded"
                and n["work"]["kind"] == "activation"}
    counts = Counter()

    def inspect(turn, programs):
        observed = Counter()
        for call, result in _dispatches(directory, programs, logs):
            counts[result.status] += 1
            observed[call.program.parent_call_id] += 1
            if paper:
                _record_write(call, result, writes)
            if call.name not in ("tool_start_role_agent", "tool_send_to_agent") or result.status != "succeeded":
                continue
            if turn is not parent or not result.receipt:
                raise ValueError("Unbound child acceptance")
            receipt = result.receipt
            activation = receipt["activation_ref"]
            child = receipt["child_ref"]
            if activation["kind"] != "activation" or activation["id"] in activations:
                raise ValueError("Invalid or duplicate activation")
            activations.add(activation["id"])
            if call.name == "tool_start_role_agent":
                if child in roles:
                    raise ValueError("Duplicate child creation")
                roles[child] = call.arguments
            elif child not in roles:
                # Programs are read by decision order. A continuation needs its original role.
                raise ValueError("Missing role for continuation")
        for item in turn["inputs"]:
            if item.get("capability_id") == "run_code":
                data = item["payload"].get("data") or {}
                if observed[item["action_id"]] < data.get("calls", 0):
                    raise ValueError("Missing PTC dispatch evidence")

    inspect(parent, allowed)
    requests = Counter()
    for turn in children:
        child = turn["session_id"]
        if child not in roles:
            raise ValueError("Unexpected child session")
        programs, request_count = _programs(turn, wire, roles[child], set())
        requests[child] += request_count
        inspect(turn, programs)
    if logs:
        raise ValueError("Orphan PTC dispatch journal")
    selected = dict.fromkeys(roles, "start_role_agent")
    checked = {child for child in roles if requests[child]}
    paper_files = {}
    owners = set()
    for name, entries in writes.items():
        writers = {sid for sid, _ in entries}
        owners.update(writers)
        paper_files[name] = (len(writers) == 1 and writers <= selected.keys()
                             and any(ok for _, ok in entries) and has_output(directory, name))
    if paper:
        paper_files["distinct_children"] = all(paper_files.values()) and len(owners) == len(writes)
    dynamic = {key: {"tools": value["tools"], "requests": requests[key], "verified": key in checked}
               for key, value in roles.items()}
    return {"aligned_tools": len(checked) == len(roles), "dispatches": dict(counts),
            "selected": selected, "paper_files": paper_files or None, "dynamic": dynamic,
            "source": "web" if trace.exists() else "journal",
            "preset_selection_verified": bool(roles) and len(checked) == len(roles),
            "delegation_verified": bool(activations) and activations <= returned,
            "activations": len(activations), "succeeded": len(activations & returned)}
