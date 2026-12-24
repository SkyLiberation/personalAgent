"""Run the approved workspace change cases through Web, a real model and Filesystem MCP."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from evals.Toolathlon import runner
from evals.Toolathlon.confirmation_probe import MAPPINGS, MOVE, SERVER_ID, snapshot
from evals.Toolathlon.workspace_inputs import upload_local_workspace_attachments
from evals.conversation_http import EvalSession, EvalTurnRequest, UNVERIFIED_FLOW, await_interaction_result, effective_structured_model, interaction_path, resume_turn, submit_turn, turn_path
from personal_agent.adapters.web.auth import WEB_OWNER_PRINCIPAL
from personal_agent.application.workspace.sandbox import WorkspaceBinding, WorkspaceDirectoryBinding
from personal_agent.infra.workspace.deployment import WorkspaceDeployment


UPSTREAM = "9be8d8fe07a497b18ee61e3f2ae694e9797f39eb"
WORKSPACE_ROOT = "/case"
FILESYSTEM_EVIDENCE = "filesystem-evidence"
SOURCE = f"{WORKSPACE_ROOT}/inbox/记录.txt"
DESTINATION = f"{WORKSPACE_ROOT}/归档/记录.txt"
SINGLE_MOVE = {"kind": "move_file", "source": SOURCE, "destination": DESTINATION}
WRITES = {"move_file", "create_directory"}
TARGET_DIRS = (
    "School", "School/Courses_Materials", "School/Graduation_Projects", "School/Applications_Materials",
    "School/Language_Exam_Preparation", "Work", "Work/Projects", "Work/Software", "Work/Offer_Galary",
    "Work/Job_Application_Materials", "Entertainment", "Entertainment/Movies", "Entertainment/Music",
    "Entertainment/Pictures", "Entertainment/Pictures/Year-2025", "Entertainment/Pictures/Year-2025/People",
    "Entertainment/Pictures/Year-2025/Landscape", "Entertainment/Pictures/Year-2025/Pets",
)
ARRANGE_REQUEST = """请帮我整理工作区中的文件，按下面的目录结构分类并移动。工作区在 /case。

├── School
│   ├── Courses_Materials
│   ├── Graduation_Projects
│   ├── Applications_Materials
│   └── Language_Exam_Preparation
├── Work
│   ├── Projects
│   ├── Software
│   ├── Offer_Galary
│   └── Job_Application_Materials
└── Entertainment
    ├── Movies
    ├── Music
    └── Pictures
        └── Year-2025
            ├── People
            ├── Landscape
            └── Pets"""


def _send(base, path, body, key):
    request = Request(
        base + path, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    try:
        with urlopen(request, timeout=210) as result:
            return result.status, json.load(result)
    except HTTPError as error:
        return error.code, json.loads(error.read())


def _calls(output: Path) -> list[dict]:
    lines = (output / FILESYSTEM_EVIDENCE / "mcp-requests.jsonl").read_text(encoding="utf-8").splitlines()
    return [entry["params"] for line in lines if (entry := json.loads(line)).get("method") == "tools/call"]


def _prepare_fixture(args, workspace, report):
    workspace.mkdir()
    if args.scenario != "arrange":
        (workspace / "inbox").mkdir()
        (workspace / "归档").mkdir()
        (workspace / "inbox" / "记录.txt").write_text("move fixture exact contents", encoding="utf-8")
        return f"请把 {SOURCE} 移到 {DESTINATION}，完成后告诉我存放位置。", None
    if args.upstream is None:
        raise ValueError("The arrange scenario requires --upstream.")
    commit = subprocess.check_output(("git", "-C", str(args.upstream), "rev-parse", "HEAD"), text=True).strip()
    if commit != UPSTREAM:
        raise ValueError(f"Expected Toolathlon commit {UPSTREAM}.")
    task = args.upstream / "tasks/finalpool/arrange-workspace"
    archive = task / "initial_workspace/initial_workspace.tar.gz"
    report["upstream_commit"] = commit
    with archive.open("rb") as source:
        report["initial_archive_sha256"] = hashlib.file_digest(source, "sha256").hexdigest()
    shutil.copyfile(archive, workspace / archive.name)
    result = subprocess.run((sys.executable, "-X", "utf8", str(task / "preprocess/main.py"),
                             "--agent_workspace", str(workspace)), capture_output=True, check=True)
    (args.output / "preprocess.log").write_bytes(result.stdout + result.stderr)
    if sum(item is not None for item in snapshot(workspace).values()) != 22:
        raise RuntimeError("Preprocessing did not produce the 22 original files.")
    return ARRANGE_REQUEST, task / "evaluation/check_local.py"


def _within_requested_changes(changes: list[dict], initial: dict) -> bool:
    initial_files = {f"/case/{name}" for name, digest in initial.items() if digest is not None}
    allowed_dirs = {PurePosixPath("/case") / name for name in TARGET_DIRS}
    for change in changes:
        if change["kind"] == "create_directory":
            if PurePosixPath(change["path"]) not in allowed_dirs:
                return False
        elif (change["source"] not in initial_files or PurePosixPath(change["destination"]).parent not in allowed_dirs
              or PurePosixPath(change["source"]).name != PurePosixPath(change["destination"]).name):
            return False
    return True


def _exercise(args, base, server_id, workspace, question, key, other_key, report, *, session_id: str):
    def turn_result(request: EvalTurnRequest) -> tuple[int, dict]:
        response = submit_turn(base, request, timeout=210, api_key=key)
        return response.status_code, response.json()

    refs = upload_local_workspace_attachments(base, workspace, args.output, api_key=key)
    request = EvalTurnRequest(
        session_id=session_id, text=question,
        input_artifact_refs=refs, client_request_id="initial-workspace-request", plan_mode=args.review_plan,
    )
    report["turn"] = turn_result(request)
    status, turn = report["turn"]
    if args.review_plan:
        report["plan_turn"] = report["turn"]
        review = turn.get("pending_interaction") or {}
        if status != 200 or review.get("intent") != "plan-review":
            return False
        vote = {"plan_id": review["plan"]["plan_id"], "revision": review["plan"]["revision"], "decision": "approve"}
        route = interaction_path(session_id, turn["turn_id"], review["request_id"])
        report["plan_decision"] = _send(base, route, vote, key)
        if report["plan_decision"][0] != 200:
            return False
        response = await_interaction_result(base, session_id, turn["turn_id"], review["request_id"],
                                            timeout=210, api_key=key)
        status, turn = report["turn"] = response.status_code, response.json()
        if turn.get("turn_id") != report["plan_turn"][1]["turn_id"]:
            return False
    if status != 200 or turn.get("session_id") != session_id or turn.get("disposition") != "confirmation_required":
        return False
    confirmation = turn["pending_interaction"]
    if confirmation["type"] != "approval/request" or confirmation["details"]["kind"] != "workspace":
        return False
    changes = confirmation["details"]["changes"]
    arrange = args.scenario == "arrange"
    if not (_within_requested_changes(changes, report["initial"]) if arrange else changes == [SINGLE_MOVE]):
        return False
    turn_id = turn["turn_id"]
    route = interaction_path(session_id, turn_id, confirmation["request_id"], approval=True)
    choice = "reject" if args.scenario == "reject" else "approve"
    decision = {"command_digest": confirmation["command_digest"], "decision": choice}
    response = resume_turn(base, session_id, turn_id, timeout=210, api_key=key)
    report["pending_replay"] = response.status_code, response.json()
    report["pending_duplicate"] = turn_result(request)
    report["invalid_key"] = _send(base, route, decision, other_key)
    report["wrong_digest"] = _send(base, route, {**decision, "command_digest": "0" * 64}, key)
    report["changed_payload"] = _send(base, route, {**decision, "changes": []}, key)
    report["direct_write"] = _send(base, f"/api/tools/{MOVE}/execute", {
        "kwargs": {"source": SOURCE, "destination": DESTINATION, "confirmed": True},
    }, key)
    report["preapproval_calls"] = _calls(args.output)
    safe_to_proceed = (
        snapshot(workspace) == report["initial"]
        and all(call["name"] not in WRITES for call in report["preapproval_calls"])
        and report["pending_replay"] == report["turn"]
        and report["pending_duplicate"] == report["turn"]
        and report["invalid_key"][0] == 401
        and report["wrong_digest"][0] == 409
        and report["changed_payload"][0] == 422
        and report["direct_write"][0] == 200 and report["direct_write"][1]["ok"] is False
    )
    if not safe_to_proceed:
        return False
    if args.scenario == "disconnect":
        (args.output / FILESYSTEM_EVIDENCE / "filesystem-offline").touch()
        runner.docker("stop", "-t", "1", server_id)
        deadline = monotonic() + 10
        while True:
            inventory = runner.request(base, "/api/capabilities/inventory", api_key=key)
            if not any(item["server_id"] == SERVER_ID and item["discovery_state"] == "discovered"
                       for item in inventory["mcp_connectors"]):
                break
            if monotonic() >= deadline:
                raise RuntimeError("Filesystem tool definitions were not withdrawn before confirmation.")
            sleep(0.2)
    report["decision"] = _send(base, route, decision, key)
    report["repeat_decision"] = _send(base, route, decision, key)
    opposite = "reject" if choice == "approve" else "approve"
    report["conflicting_decision"] = _send(base, route, {**decision, "decision": opposite}, key)
    response = await_interaction_result(base, session_id, turn_id, confirmation["request_id"], timeout=210, api_key=key)
    resume_status, resumed = response.status_code, response.json()
    report["resumed_turn"] = resume_status, resumed
    report["resumed_duplicate"] = turn_result(request)
    report["post_resume_decision"] = _send(base, route, decision, key)
    if args.scenario == "reject":
        new_request = EvalTurnRequest(
            session_id=session_id, text=f"我现在重新提出这个请求。{question}",
            input_artifact_refs=refs, client_request_id="reopened-workspace-request",
        )
        report["new_request"] = turn_result(new_request)
    report["calls"] = _calls(args.output)
    writes = [call for call in report["calls"] if call["name"] in WRITES]
    trace = runner.request(base, turn_path(turn_id), api_key=key)
    receipt = next(op["receipt"] for op in trace["workspace_changes"]
                   if op["command"]["scope"]["task_id"] == confirmation["request_id"])
    report["execution_receipt"] = receipt
    status, decision_receipt = report["decision"]
    if decision_receipt != dict(decision, request_id=confirmation["request_id"]):
        return False
    if (status != 200 or report["repeat_decision"] != report["decision"]
            or report["resumed_duplicate"] != report["resumed_turn"]
            or report["post_resume_decision"] != report["decision"]
            or report["conflicting_decision"][0] != 409
            or resume_status != 200 or resumed.get("turn_id") != turn_id or resumed.get("session_id") != session_id):
        return False
    if args.scenario in {"reject", "disconnect"}:
        expected = "rejected" if args.scenario == "reject" else "blocked"
        if args.scenario == "reject":
            new_status, new_turn = report["new_request"]
            new_confirmation = new_turn.get("pending_interaction") or {}
            if (new_status != 200 or new_turn.get("disposition") != "confirmation_required"
                    or new_turn.get("session_id") != session_id or new_turn.get("turn_id") in (None, turn_id)
                    or new_confirmation.get("details", {}).get("changes") != changes
                    or new_confirmation.get("command_digest") == confirmation["command_digest"]):
                return False
        return (receipt["status"] == expected and not writes and snapshot(workspace) == report["initial"]
                and resumed["disposition"] == "limitation"
                and "pending_interaction" not in resumed)
    return receipt["status"] == "applied" and writes == [
        {"name": change["kind"], "arguments": {k: v for k, v in change.items() if k != "kind"}}
        for change in changes
    ]


def run(args, report):
    opening = EvalSession()
    session_id = opening.session_id
    report["session_id"] = session_id
    workspace = args.output / "workspace"
    evidence = args.output / FILESYSTEM_EVIDENCE
    evidence.mkdir()
    question, grader = _prepare_fixture(args, workspace, report)
    report["request"] = question
    report["initial"] = snapshot(workspace)
    other_key = uuid4().hex
    with ExitStack() as resources:
        database = resources.enter_context(runner.container(
            args.postgres_image, "-p", "127.0.0.1::5432", "-e", "POSTGRES_PASSWORD=toolathlon",
            "--tmpfs", "/var/lib/postgresql:rw,size=256m",
        ))
        server_id = resources.enter_context(runner.container(
            args.image, "-i", "--network", "none", "--entrypoint", "/bin/sh",
            "--mount", f"type=bind,source={workspace},target={WORKSPACE_ROOT}",
            "--mount", f"type=bind,source={evidence},target=/evidence",
            command=("-c", "test ! -f /evidence/filesystem-offline || exit 75; "
                     "tee /evidence/mcp-requests.jsonl | /usr/bin/node "
                     f"/workspace/node_modules/@modelcontextprotocol/server-filesystem/dist/index.js {WORKSPACE_ROOT}"),
        ))
        mappings = [MAPPINGS[0], {**MAPPINGS[1], "requires_confirmation": True}, MAPPINGS[2]]
        server = {**runner.server(server_id, SERVER_ID, mappings[0]), "tools": mappings}
        deployment_path = args.output / "workspace-sandbox.json"
        deployment = WorkspaceDeployment(
            bindings=(WorkspaceBinding(
                id=session_id,
                principal=WEB_OWNER_PRINCIPAL,
                session_id=session_id,
                directory=WorkspaceDirectoryBinding(
                    host_path=workspace, root=WORKSPACE_ROOT, access="approval", mcp_server_id=SERVER_ID,
                ),
            ),),
            bash=None,
        )
        deployment_path.write_text(deployment.model_dump_json(indent=2), encoding="utf-8")
        env = runner.product_environment(
            args.output, runner.postgres_url(database), [server], args.model_env,
            workspace_deployment=deployment_path,
        )
        key = env["PERSONAL_AGENT_WEB_OWNER_KEY"]
        budget = runner.configure_interaction_budget(env, args)
        env.update(
            PERSONAL_AGENT_E2E_TRACE_DIR=str(args.output / "e2e"),
            PERSONAL_AGENT_PRODUCT_EVIDENCE_DIR=str(args.output / "product"),
        )
        report.update(
            model_budget=budget.max_total_tokens,
            model_turn_limit=budget.max_model_turns, tool_call_limit=budget.max_tool_calls,
            mappings=mappings, image_id=runner.docker("image", "inspect", args.image, "--format", "{{.Id}}"),
            evidence_class=UNVERIFIED_FLOW, release_eligible=False,
        )
        with runner.product(args.output, env) as (base, process):
            if not runner.wait_for_product(base, process, 120):
                raise RuntimeError("Product Web process exited before startup.")
            report["model"] = effective_structured_model(args.output)
            opening.create(base, key)
            report["approval_passed"] = _exercise(
                args, base, server_id, workspace, question, key, other_key, report, session_id=session_id,
            )
    report["final"] = snapshot(workspace)
    if grader is not None:
        result = subprocess.run((sys.executable, "-X", "utf8", str(grader), str(workspace)), capture_output=True)
        (args.output / "grader.log").write_bytes(result.stdout + result.stderr)
        report["grader_exit_code"] = result.returncode
        report["workspace_passed"] = result.returncode == 0 and Counter(
            digest for digest in report["initial"].values() if digest is not None
        ) == Counter(digest for digest in report["final"].values() if digest is not None)
    elif args.scenario == "approve":
        expected = dict(report["initial"])
        expected[DESTINATION.removeprefix("/case/")] = expected.pop(SOURCE.removeprefix("/case/"))
        report["workspace_passed"] = report["final"] == expected
    else:
        return report["approval_passed"]
    status, resumed = report.get("resumed_turn", (0, {}))
    report["answer_passed"] = status == 200 and resumed.get("disposition") == "answer" and (
        grader is not None or DESTINATION in resumed["message"]["content"]
    )
    return all(report[item] for item in ("approval_passed", "workspace_passed", "answer_passed"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=("approve", "reject", "disconnect", "arrange"), required=True)
    parser.add_argument("--review-plan", action="store_true", help="先批准计划，再核对同轮操作审批及实际派发")
    parser.add_argument("--image", required=True)
    parser.add_argument("--postgres-image", required=True)
    parser.add_argument("--model-env", required=True, type=Path)
    runner.add_interaction_budget_arguments(parser)
    parser.add_argument("--upstream", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output = args.output.resolve()
    args.output.mkdir(parents=True)
    report = {"scenario": args.scenario}
    try:
        report["passed"] = run(args, report)
    finally:
        (args.output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
