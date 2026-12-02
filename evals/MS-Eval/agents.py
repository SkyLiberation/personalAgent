"""Collect one answer through each agent's normal conversation entry."""

from __future__ import annotations

from importlib import import_module
import json
from pathlib import Path
import subprocess
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from pydantic import BaseModel

from evals.conversation_http import WebSettingsSnapshot, product, submit_turn, turn_path, wait_for_product
from evals.deepseek_runtime import native_runtime
from evals.run_deepseek_harness import CHECKOUT, SDK_SOURCE
from evals.Toolathlon.runner import container, postgres_url, product_environment
from personal_agent.adapters.web.routes.conversation import ConversationTurnRequest, ConversationTurnResponse
from personal_agent.kernel.config_models import MCPServerConfig
from personal_agent.kernel.mcp_names import mcp_tool_name

comparison = import_module("evals.BrowseComp-Plus.agents")
ModelSettings = comparison.ModelSettings
SERVER_ID = "mseval"
TIMEOUT = 1200
OUTPUT_TOKENS = 32768
BUDGET = comparison.RunBudget(max_model_steps=64, max_total_tokens=8_000_000)
HARNESS_IMAGE = "personal-agent-dsh-runtime:0.2.2-rc.5"


class Delivery(BaseModel):
    reason: str
    session_id: str | None = None
    answer: str = ""
    model_steps: int = 0
    aligned_tools: bool = False
    error: str | None = None


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def personal(prompt: str, out: Path, config: MCPServerConfig, model_env: Path, model: ModelSettings) -> Delivery:
    with container("pgvector/pgvector:pg17", "-p", "127.0.0.1::5432", "-e", "POSTGRES_PASSWORD=toolathlon",
                   "--tmpfs", "/var/lib/postgresql:rw,size=256m") as database:
        env = product_environment(out, postgres_url(database), [config.model_dump(mode="json")], model_env)
        auth = env["PERSONAL_AGENT_WEB_OWNER_KEY"]
        env.update(
            PERSONAL_AGENT_PROMPT_LANGUAGE="en",
            PERSONAL_AGENT_WORKSPACE_CHANGES="",
            PERSONAL_AGENT_CONVERSATION_TOOLS='{"enabled_groups":["conversation_control","extensions"]}',
            PERSONAL_AGENT_INTERACTION_MAX_MODEL_TURNS=str(BUDGET.max_model_steps),
            PERSONAL_AGENT_INTERACTION_MAX_TOTAL_TOKENS=str(BUDGET.max_total_tokens),
            PERSONAL_AGENT_INTERACTION_MAX_TOOL_CALLS="unlimited",
            PERSONAL_AGENT_INTERACTION_MAX_CONCURRENCY="1",
            PERSONAL_AGENT_E2E_TRACE_DIR=str(out / "e2e"),
            PERSONAL_AGENT_PRODUCT_EVIDENCE_DIR=str(out / "product"),
        )
        with product(out, env, sdk_directory=out / "sdk") as (base, process):
            if not wait_for_product(base, process, 60):
                raise RuntimeError("PersonalAgent Web exited before readiness")
            settings = WebSettingsSnapshot.model_validate_json((out / "web-settings.json").read_bytes())
            if (settings.budget.max_model_turns, settings.budget.max_total_tokens,
                settings.budget.max_tool_calls, settings.budget.max_concurrency) != (
                BUDGET.max_model_steps, BUDGET.max_total_tokens, None, 1,
            ):
                raise ValueError("PersonalAgent selected a different run budget")
            if (settings.structured.model, settings.structured.provider_host) != (
                model.model, urlsplit(model.base_url).hostname,
            ):
                raise ValueError("PersonalAgent selected a different model or provider")
            request = ConversationTurnRequest(session_id=uuid4().hex, text=prompt, client_request_id=uuid4().hex,
                                              create_session=True)
            write_json(out / "request.json", request.model_dump(mode="json"))
            response = submit_turn(base, request, timeout=TIMEOUT, api_key=auth)
            (out / "turn-response.json").write_bytes(response.content)
            turn = ConversationTurnResponse.model_validate_json(response.raise_for_status().content)
            if turn.session_id != request.session_id:
                raise ValueError("PersonalAgent returned a different session")
            trace = httpx.get(base + turn_path(turn.turn_id), headers={"Authorization": f"Bearer {auth}"},
                              timeout=30).raise_for_status()
            (out / "turn-trace.json").write_bytes(trace.content)
    expected = {mcp_tool_name(SERVER_ID, tool.remote_name) for tool in config.tools}
    controls = {"control_working_plan", "control_request_clarification", "control_report_turn_status"}
    requests = [json.loads(path.read_bytes()) for path in sorted((out / "sdk").glob("*.http.request.json"))]
    inventory = [{tool["function"]["name"] for tool in row.get("tools", ())} for row in requests]
    return Delivery(reason=turn.disposition, session_id=turn.session_id, answer=turn.message.content,
                    model_steps=len(requests), aligned_tools=bool(inventory) and all(
                        tools - controls == expected for tools in inventory
                    ))


def deepseek(prompt: str, out: Path, config: MCPServerConfig, model: ModelSettings,
             provider_key: str, image: str) -> Delivery:
    revision = subprocess.check_output(("git", "-C", str(CHECKOUT), "rev-parse", "HEAD"), text=True).strip()
    scheme = comparison.QuestionTools(SERVER_ID, {}, "workspace_operation")
    port = urlsplit(config.endpoint).port
    profile = comparison.write_harness_profile(out / "profile", port, model, BUDGET, tools=scheme)
    rows = json.loads(profile.read_bytes())
    rows[-1]["insert"][1]["config"]["headers"] = config.headers
    rows.insert(-1, {"id": "system-prompt", "config": {"includeRuntimeContext": False,
                  "includeHarnessIdentity": False, "personaPrefix": "You are a helpful assistant. Use the available tools."}})
    write_json(profile, rows)
    write_json(out / "sdk-identity.json", {"source_revision": revision})
    cwd = out / "harness-cwd"
    cwd.mkdir()
    with native_runtime(out, profile, SDK_SOURCE, image=image, workspace="/workspace",
                        mounts=(f"type=bind,source={cwd},target=/workspace,readonly",), provider=scheme.provider,
                        model=model.model, provider_key=provider_key, output_limit=OUTPUT_TOKENS,
                        timeout=TIMEOUT, memory_mb=768) as (driver, _):
        budget = out / "runtime-records/effective-budget.json"
        if comparison.RunBudget.model_validate_json(budget.read_bytes()) != BUDGET:
            raise ValueError("DeepSeek Harness selected a different run budget")
        result = driver.start_session(uuid4().hex).run(prompt)
        write_json(out / "turn.json", {"session_id": result.session_id, "finish_reason": result.finish_reason,
                                       "events": result.events})
    profile_rows = json.loads(profile.read_bytes())
    del profile_rows[-1]["insert"][1]["config"]["headers"]
    write_json(profile, profile_rows)
    expected = {f"mcp__{SERVER_ID}__{tool.remote_name}" for tool in config.tools}
    inventories = [{tool["name"] for tool in event["data"]["header"]["tools"]}
                   for event in result.events if event["type"] == "request/header"]
    return Delivery(reason=result.finish_reason or "no_terminal", session_id=result.session_id,
                    answer=result.final_response or "", model_steps=sum(
                        event["type"] == "step/start" for event in result.events
                    ), aligned_tools=bool(inventories) and all(tools == expected for tools in inventories))
