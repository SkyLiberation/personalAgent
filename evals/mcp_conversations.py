"""Run multi-turn MCP-only simulations through the two production hosts."""

from collections import Counter
from contextlib import contextmanager
import json
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from evals.conversation_http import (
    EVAL_PROFILE, EvalTurnRequest, WebProfile, WebSettingsSnapshot, await_interaction_result, interaction_path, product, request, submit_turn,
    turn_path, wait_for_product,
)
from evals.deepseek_runtime import native_runtime
from evals.longDS.run_longds_harness import write_record
from evals.mcp_harness_profile import OUTPUT_LIMIT, ModelSettings, QuestionTools, RunBudget, write_harness_profile
from evals.run_deepseek_harness import SDK_SOURCE
from evals.Toolathlon.runner import container, docker, postgres_url, product_environment
from personal_agent.adapters.web.routes.conversation import ConversationTurnResponse
from personal_agent.application.conversation.interaction_views import QuestionRequest
from personal_agent.kernel.config_models import MCPServerConfig
from personal_agent.kernel.mcp_names import mcp_tool_name


BUDGET = RunBudget(max_model_steps=16, max_total_tokens=500_000)
TIMEOUT = 1200
HARNESS_IMAGE = "personal-agent-dsh-runtime:0.2.2-rc.5"
GOALS = {"get_goal", "create_goal", "update_goal"}
CONTROLS = {"todo_write", "control_request_clarification", "control_report_turn_status", "control_restrict_execution", "exit_plan_mode"}


def audit_personal_wire(out: Path, expected: set[str], model: str) -> int:
    paths = list((out / "sdk").glob("*.http.request.json"))
    if not paths:
        raise ValueError("Missing PersonalAgent wire evidence")
    for path in paths:
        wire = json.loads(path.read_bytes())
        names = {t["function"]["name"] for t in wire["tools"]}
        if (names & GOALS or names - CONTROLS != expected or wire["model"] != model
                or wire.get("max_completion_tokens", wire.get("max_tokens")) != OUTPUT_LIMIT):
            raise ValueError(f"Unexpected Web wire tools or limits in {path.name}: {sorted(names)}")
    return len(paths)


@contextmanager
def personal(out: Path, config: MCPServerConfig, model_env: Path, model: ModelSettings, *, accept_task_failure: bool = False):
    with container("pgvector/pgvector:pg17", "-p", "127.0.0.1::5432", "-e", "POSTGRES_PASSWORD=toolathlon",
                   "--tmpfs", "/var/lib/postgresql:rw,size=256m") as db:
        env = product_environment(out, postgres_url(db), [config.model_dump(mode="json")], model_env)
        env.update(
            PERSONAL_AGENT_PROMPT_LANGUAGE="en",
            PERSONAL_AGENT_CONVERSATION_TOOLS='{"enabled_groups":["conversation_control","extensions"]}',
            PERSONAL_AGENT_ANSWER_RESULT="{}", PERSONAL_AGENT_INTERACTION_MAX_CONCURRENCY="1",
            PERSONAL_AGENT_INTERACTION_MAX_TOOL_CALLS="unlimited",
            PERSONAL_AGENT_INTERACTION_MAX_MODEL_TURNS=str(BUDGET.max_model_steps),
            PERSONAL_AGENT_INTERACTION_MAX_TOTAL_TOKENS=str(BUDGET.max_total_tokens),
            PERSONAL_AGENT_E2E_TRACE_DIR=str(out / "e2e"), PERSONAL_AGENT_PRODUCT_EVIDENCE_DIR=str(out / "product"),
        )
        owner = env["PERSONAL_AGENT_WEB_OWNER_KEY"]
        session = uuid4().hex
        with product(out, env, sdk_directory=out / "sdk") as (base, process):
            if not wait_for_product(base, process, 60):
                raise RuntimeError("PersonalAgent Web failed to start")
            settings = WebSettingsSnapshot.model_validate_json((out / "web-settings.json").read_bytes())
            budget = settings.budget
            if ((budget.max_model_turns, budget.max_total_tokens, budget.max_concurrency, budget.max_tool_calls)
                    != (BUDGET.max_model_steps, BUDGET.max_total_tokens, 1, None)
                    or settings.session_goal_enabled or settings.observers or settings.profile != WebProfile.capture(EVAL_PROFILE) or settings.structured.model != model.model
                    or settings.structured.provider_host != urlsplit(model.base_url).hostname):
                raise ValueError("Unexpected Web model, budget, session Goal or verification hooks")
            expected = {mcp_tool_name(config.server_id, tool.remote_name) for tool in config.tools}
            operations = Counter()
            turns = 0
            question = None
            recorded = {}

            def reply(text: str) -> str:
                nonlocal turns, question
                turns += 1
                body = EvalTurnRequest(session_id=session, text=text, client_request_id=uuid4().hex,
                                       create_session=turns == 1)
                if question is None:
                    response = submit_turn(base, body, timeout=TIMEOUT, api_key=owner)
                else:
                    turn_id, request_id = question
                    request(base, interaction_path(session, turn_id, request_id), {"answer": text}, api_key=owner)
                    response = await_interaction_result(base, session, turn_id, request_id, timeout=TIMEOUT, api_key=owner)
                (out / f"reply-{turns:03}.json").write_bytes(response.content)
                turn = ConversationTurnResponse.model_validate_json(response.raise_for_status().content)
                pending = turn.pending_interaction
                question = (turn.turn_id, pending.request_id) if isinstance(pending, QuestionRequest) else None
                accepted = {"answer", "question_required", "limitation"}
                if accept_task_failure:
                    accepted.add("failed")
                if turn.session_id != session or turn.disposition not in accepted:
                    raise ValueError(f"Unexpected Web turn {turn.disposition}")
                trace = request(base, turn_path(turn.turn_id), api_key=owner, timeout=30)
                write_record(out / f"trace-{turns:03}.json", trace)
                if turn.disposition == "failed" and trace.get("failure"):
                    raise ValueError(f"Web runtime failure: {trace['failure'].get('reason_code')}")
                decisions = trace["model_decisions"]
                operations.update(row["operation"] for row in decisions[recorded.get(turn.turn_id, 0):])
                recorded[turn.turn_id] = len(decisions)
                calls = [call["function"]["name"] for row in decisions
                         for call in ((row.get("assistant") or {}).get("payload", {}).get("tool_calls") or [])]
                if (not decisions or set(operations) != {"agent_interaction_turn"} or GOALS.intersection(calls)
                        or trace.get("goal_round")):
                    raise ValueError("Unexpected Goal operation or model call outside the main decision loop")
                return turn.message.content

            yield reply
            sends = audit_personal_wire(out, expected, model.model)
            write_record(out / "mode.json", {
                "session_goal_enabled": settings.session_goal_enabled, "goal_calls": 0, "hooks": [],
                "operations": operations, "wire_requests": sends, "session": session,
            })


@contextmanager
def deepseek(out: Path, config: MCPServerConfig, model: ModelSettings, key: str, image: str, *, accept_blocked: bool = False):
    tools = QuestionTools(config.server_id, {}, config.server_id)
    profile = write_harness_profile(out / "profile", urlsplit(config.endpoint).port, model, BUDGET, tools=tools,
                                    headers=config.headers, per_turn=True)
    workspace = out / "workspace"
    workspace.mkdir()
    expected = {f"mcp__{config.server_id}__{t.remote_name}" for t in config.tools}
    try:
        with native_runtime(out, profile, SDK_SOURCE, image=image, workspace="/workspace",
                            mounts=(f"type=bind,source={workspace},target=/workspace,readonly",),
                            provider=tools.provider, model=model.model, provider_key=key, output_limit=OUTPUT_LIMIT,
                            timeout=TIMEOUT, memory_mb=768) as (driver, name):
            receipt = out / "runtime-records/effective-budget.json"
            if RunBudget.model_validate_json(receipt.read_bytes()) != BUDGET or docker("exec", name, "ls", "-A", "/workspace"):
                raise ValueError("Unexpected Harness budget or workspace contents")
            session = driver.start_session(uuid4().hex)
            turns = 0
            inventory = None

            def reply(text: str) -> str:
                nonlocal turns, inventory
                turns += 1
                result = session.run(text)
                write_record(out / f"turn-{turns:03}.json", {"events": result.events, "reason": result.finish_reason,
                                                              "session": result.session_id})
                headers = [event["data"]["header"] for event in result.events if event["type"] == "request/header"]
                for header in headers:
                    inventory = {t["name"] for t in header["tools"]}
                    if inventory != expected:
                        raise ValueError("Unexpected Harness request tool inventory")
                terminal_block = accept_blocked and result.finish_reason == "blocked"
                if (inventory != expected or result.session_id != session.id
                        or not (terminal_block or result.finish_reason == "completed" and result.final_response)):
                    raise ValueError(f"Unexpected Harness tools or terminal state: {result.finish_reason}")
                return result.final_response or ""

            yield reply
            write_record(out / "mode.json", {"session": session.id, "turns": turns, "tools": sorted(expected),
                                              "goal_calls": 0, "verifier_calls": 0})
    finally:
        # The per-simulation bearer token is ephemeral; retain the profile without credentials.
        rows = json.loads(profile.read_bytes())
        for row in rows:
            for plugin in row.get("insert", []):
                plugin.get("config", {}).pop("headers", None)
        write_record(profile, rows)
