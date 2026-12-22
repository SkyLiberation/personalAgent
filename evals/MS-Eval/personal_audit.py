"""Reconcile accepted child sessions with archived Web traces and physical model requests."""

from collections import Counter
from collections.abc import Iterator
from contextlib import closing, contextmanager
import json
from pathlib import Path, PurePosixPath
from shutil import copyfile
import sqlite3
from tempfile import TemporaryDirectory

from personal_agent.application.conversation.models import ConversationMessage
from personal_agent.infra.storage.conversation_revision import decode_revision
from personal_agent.kernel.prompts import create_prompt_catalog

from .evidence import ARTIFACTS, has_output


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


@contextmanager
def _journal(file: Path) -> Iterator[sqlite3.Connection]:
    wal = file.with_suffix(".sqlite3-wal")
    if not wal.exists() or not wal.stat().st_size:
        with closing(sqlite3.connect(file.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            yield db
        return

    # Immutable mode ignores the WAL. Let SQLite rebuild its shared index off the sealed archive.
    with TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / file.name
        copyfile(file, snapshot)
        copyfile(wal, Path(tmp) / wal.name)
        with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError(f"Corrupt journal in {file.parent}")
            yield db


def _turns(directory: Path, exclude_session: str | None):
    file = directory / "product-data/conversation_journal/sessions.sqlite3"
    if not file.exists():
        return
    with _journal(file) as db:
        history = {}
        for turn_id, session, speaker, text, reply, revision in db.execute(
            "SELECT t.id, t.session_id, t.input_role, t.input_text, t.predecessor_reply, "
            "(SELECT MAX(number) FROM revision WHERE turn_id=t.id) "
            "FROM turn t WHERE t.session_id IS NOT ? ORDER BY t.session_id, t.number", (exclude_session,)
        ):
            messages = history.setdefault(session, [])
            if reply is not None:
                messages.append(ConversationMessage(role="assistant", content=reply))
            messages.append(ConversationMessage(role=speaker, content=text))
            with closing(db.execute(
                "SELECT number, facts FROM revision WHERE turn_id=? ORDER BY number DESC", (turn_id,)
            )) as revisions:
                turn = decode_revision(revisions, revision=revision, messages=tuple(messages))
            yield turn.model_dump(mode="json")


def _record_writes(turn: dict, writes: dict) -> None:
    results = {item["action_id"]: item for item in turn["inputs"] if item.get("kind") == "tool_result"}
    for decision in turn["model_decisions"]:
        for call in (decision.get("assistant") or {}).get("payload", {}).get("tool_calls") or []:
            function = call["function"]
            name = function["name"].removeprefix("mcp__mseval__")
            if name != "pptx_save_presentation" and not (
                name.startswith("excel_") and not name.startswith(("excel_read_", "excel_get_", "excel_list_"))
            ):
                continue
            if call["id"] not in results:
                continue
            args = json.loads(function["arguments"])
            target = PurePosixPath(args.get("filepath") or args.get("file_path") or "").name
            if target in writes:
                writes[target].append((turn["session_id"], results[call["id"]]["status"] == "succeeded"))


def audit(directory: Path, *, paper: bool = False) -> dict:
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
    actions = {call["id"]: call["function"] for decision in parent["model_decisions"]
               for call in ((decision.get("assistant") or {}).get("payload", {}).get("tool_calls") or [])}
    writes = {name: [] for name in ARTIFACTS} if paper else {}
    if paper:
        _record_writes(parent, writes)
    selected = {}
    roles = {}
    activations = set()
    returned = set()
    for item in parent["inputs"]:
        name = item.get("capability_id")
        notice = item.get("deferred_notice")
        if notice and notice["status"] == "succeeded":
            returned.add(notice["work"]["id"])
        if item.get("status") != "succeeded":
            continue
        if name == "start_agent":
            raise ValueError("动态角色预设执行了普通委派")
        if name not in {"start_role_agent", "send_to_agent"}:
            continue
        data = item["payload"]["data"]
        if data.get("status") != "accepted":
            continue
        activations.add(data["activation_ref"]["id"])
        if name == "send_to_agent":
            continue
        child = data["child_ref"]
        selected[child] = name
        roles[child] = json.loads(actions[item["action_id"]]["arguments"])
    sdk = directory / "sdk"
    wire = {}
    for path in sdk.glob("*.http.response.json"):
        entry = json.loads(path.read_bytes())
        attempt = (entry.get("transport") or {}).get("attempt_id")
        if attempt and entry.get("status_code") == 200:
            wire[attempt] = sdk / (entry["send_id"] + ".http.request.json")
    verified = {ref: True for ref in roles}
    requests = Counter()
    prompts = create_prompt_catalog("en")
    for turn in children:
        if paper:
            _record_writes(turn, writes)
        child = turn["session_id"]
        if child not in roles:
            continue
        role = roles[child]
        expected = set(role["tools"])
        context = prompts.render("conversation.role.context", persona=json.dumps(role["persona"], ensure_ascii=False))
        if set(turn["agent_binding"]["tools"]["allow"]) != expected:
            verified[child] = False
        for decision in turn["model_decisions"]:
            for attempt in decision["attempts"]:
                if not (path := wire.get(attempt["attempt_id"])):
                    if attempt["decode_status"] == "decoded":
                        verified[child] = False
                    continue
                request = json.loads(path.read_bytes())
                requests[child] += 1
                tools = {t["function"]["name"] for t in request.get("tools", [])}
                if not tools <= expected or not any(m["role"] == "user" and context in m["content"]
                                                    for m in request["messages"]):
                    verified[child] = False
    checked = [key for key in roles if verified[key] and requests[key]]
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
    return {"selected": selected, "paper_files": paper_files or None, "dynamic": dynamic,
            "source": "web" if trace.exists() else "journal",
            "preset_selection_verified": bool(roles) and len(checked) == len(roles),
            "delegation_verified": bool(activations) and activations <= returned,
            "activations": len(activations), "succeeded": len(activations & returned)}
