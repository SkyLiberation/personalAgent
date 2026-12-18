"""Collect one answer through each agent's normal conversation entry."""

from __future__ import annotations

from importlib import import_module
import json
from pathlib import Path
import subprocess
from time import monotonic, sleep
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from pydantic import BaseModel

from evals.conversation_http import (
    EVAL_PROFILE, EvalTurnRequest, WebProfile, WebSettingsSnapshot, product, submit_input, turn_path, wait_for_product,
)
from evals.deepseek_runtime import native_runtime
from evals.run_deepseek_harness import CHECKOUT, SDK_SOURCE
from evals.Toolathlon.runner import container, postgres_url, product_environment
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.observation.visible_messages import visible_message_drafts
from personal_agent.kernel.config_models import DeferredWorkConfig, InteractionLoopConfig, MCPServerConfig, Profile
from personal_agent.kernel.mcp_names import mcp_tool_name

from .gateway import WORKSPACE
from .evidence import audit, model_steps
from .presets import VERSION, Role, write_profile

comparison = import_module("evals.BrowseComp-Plus.agents")
ModelSettings = comparison.ModelSettings
SERVER_ID = "mseval"
CASE_TIMEOUT_SECONDS = 90 * 60
OUTPUT_TOKENS = 32768
DEFERRED = DeferredWorkConfig(local_agents=True, deadline_seconds=CASE_TIMEOUT_SECONDS)
TREE_BUDGET = comparison.RunBudget(max_model_steps=160, max_total_tokens=8_000_000)


class Delivery(BaseModel):
    reason: str
    session_id: str | None = None
    answer: str = ""
    model_steps: int = 0
    aligned_tools: bool = False
    error: str | None = None
    preset_selection_verified: bool | None = None
    delegation_verified: bool | None = None


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def personal_profile(*, no_budget: bool) -> Profile:
    plugins = tuple(name for name in EVAL_PROFILE.plugins if not (no_budget and name == "budget"))
    return Profile(plugins=(*plugins, "dynamic-role"))


def personal(prompt: str | None, out: Path, config: MCPServerConfig, model_env: Path,
             model: ModelSettings, profile: Profile) -> Delivery | None:
    with container("paradedb/paradedb:latest", "-p", "127.0.0.1::5432", "-e", "POSTGRES_PASSWORD=toolathlon",
                   "--tmpfs", "/var/lib/postgresql:rw,size=256m") as database:
        env = product_environment(out, postgres_url(database), [config.model_dump(mode="json")], model_env)
        auth = env["PERSONAL_AGENT_WEB_OWNER_KEY"]
        env.pop("PERSONAL_AGENT_INTERACTION_MAX_AGENT_CALLS", None)
        env.update(
            PERSONAL_AGENT_PROMPT_LANGUAGE="en",
            PERSONAL_AGENT_PROFILE=profile.model_dump_json(),
            PERSONAL_AGENT_DEFERRED_WORK=DEFERRED.model_dump_json(exclude_unset=True),
            PERSONAL_AGENT_ANSWER_RESULT="{}",
            PERSONAL_AGENT_CONVERSATION_TOOLS='{"enabled_groups":["conversation_control","extensions","delegation"]}',
            PERSONAL_AGENT_INTERACTION_MAX_MODEL_TURNS=str(TREE_BUDGET.max_model_steps),
            PERSONAL_AGENT_INTERACTION_MAX_TOTAL_TOKENS=str(TREE_BUDGET.max_total_tokens),
            PERSONAL_AGENT_INTERACTION_MAX_TOOL_CALLS="unlimited",
            PERSONAL_AGENT_INTERACTION_MAX_CONCURRENCY="1",
            PERSONAL_AGENT_E2E_TRACE_DIR=str(out / "e2e"),
            PERSONAL_AGENT_PRODUCT_EVIDENCE_DIR=str(out / "product"),
        )
        with product(out, env, sdk_directory=out / "sdk", shutdown_timeout_seconds=150) as (base, process):
            if not wait_for_product(base, process, 60):
                raise RuntimeError("PersonalAgent Web exited before readiness")
            settings = WebSettingsSnapshot.model_validate_json((out / "web-settings.json").read_bytes())
            if (settings.budget.max_model_turns, settings.budget.max_total_tokens,
                settings.budget.max_tool_calls, settings.budget.max_concurrency) != (
                TREE_BUDGET.max_model_steps, TREE_BUDGET.max_total_tokens, None, 1,
            ):
                raise ValueError("PersonalAgent selected a different run budget")
            if (settings.structured.model, settings.structured.provider_host) != (
                model.model, urlsplit(model.base_url).hostname,
            ):
                raise ValueError("PersonalAgent selected a different model or provider")
            if (settings.profile != WebProfile.capture(profile) or settings.session_goal_enabled
                    or settings.budget.max_agent_calls != InteractionLoopConfig().max_agent_calls
                    or not settings.conversation_tools.enables("delegation")):
                raise ValueError("Unexpected active profile or delegation budget")
            with httpx.Client(base_url=base, headers={"Authorization": f"Bearer {auth}"}, timeout=30) as client:
                inventory = client.get("/api/capabilities/inventory").raise_for_status().json()
                write_json(out / "web-inventory.json", inventory)
                preset, = inventory["presets"]
                available = {t["tool_name"] for t in preset["local_tools"]}
                if not {"start_agent", "start_role_agent", "await_results"} <= available:
                    raise ValueError("Local delegation tools unavailable")
                if set(preset["mcp_tools"]) != {mcp_tool_name(config.server_id, t.remote_name) for t in config.tools}:
                    raise ValueError("Incomplete MCP inventory")
                if prompt is None:
                    return None
                session = uuid4().hex
                body = EvalTurnRequest(session_id=session, text=prompt, client_request_id=uuid4().hex,
                                       create_session=True)
                write_json(out / "request.json", body.model_dump(mode="json"))
                deadline = monotonic() + CASE_TIMEOUT_SECONDS
                submit_input(base, session, body, timeout=30, api_key=auth).raise_for_status()
                while monotonic() < deadline:
                    sleep(2)
                    turns = client.get(f"/api/conversation/sessions/{session}/turns",
                                       timeout=max(0.1, deadline - monotonic())).raise_for_status().json()
                    if turns and turns[-1]["disposition"] not in ("pending", "waiting_results"):
                        break
                else:
                    raise TimeoutError("Web session exceeded its deadline")
                turn = turns[-1]
                response = client.get(turn_path(turn["turn_id"]), timeout=150).raise_for_status()
                (out / "turn-trace.json").write_bytes(response.content)
                trace = InteractionTrace.model_validate_json(response.content)
                if trace.session_id != session:
                    raise ValueError("Unexpected Web session")
                messages = visible_message_drafts(trace, waiting=False, deferred_closed=True)
                answer = next((m.text for m in messages if m.kind == "answer"), "")
    requests = sorted((out / "sdk").glob("*.http.request.json"), key=lambda p: p.stat().st_mtime_ns)
    expected = {mcp_tool_name(config.server_id, tool.remote_name) for tool in config.tools}
    names = {item["function"]["name"] for item in json.loads(requests[0].read_bytes()).get("tools", [])} if requests else set()
    return Delivery(reason=turn["disposition"], session_id=session, answer=answer, model_steps=len(requests),
                    aligned_tools={"tool_start_role_agent", "tool_start_agent", *expected} <= names)


def deepseek(prompt: str | None, out: Path, config: MCPServerConfig, model: ModelSettings,
             provider_key: str, image: str, roster: tuple[Role, ...]) -> Delivery | None:
    root = uuid4().hex
    revision = subprocess.check_output(("git", "-C", str(CHECKOUT), "rev-parse", "HEAD"), text=True).strip()
    write_json(out / "identity.json", {"root": root, "sdk_revision": revision})
    cwd = out / "harness-cwd"
    cwd.mkdir()
    profile = write_profile(out / "profile", root, model, config, roster)
    records = out / "runtime-records"
    try:
        with native_runtime(out, profile, SDK_SOURCE, image=image, workspace=WORKSPACE,
                            mounts=(f"type=bind,source={cwd},target={WORKSPACE},readonly",),
                            provider="mseval-model", model=model.model, provider_key=provider_key,
                            output_limit=None, timeout=CASE_TIMEOUT_SECONDS, memory_mb=1024,
                            expected_version=VERSION) as (driver, _):
            registered = json.loads((records / "registry.json").read_bytes())
            if {r["id"] for r in registered if not r.get("broken")} != {r.name for r in roster}:
                raise ValueError("DSH failed to load the full MS-Eval roster")
            if prompt is None:
                return None
            from evals.SwarmBench.sdk_episode import collect_tree
            with (out / "events.jsonl").open("w", encoding="utf-8", buffering=1) as events, \
                    (out / "children.jsonl").open("w", encoding="utf-8", buffering=1) as children:
                result = collect_tree(driver.client, root, prompt, CASE_TIMEOUT_SECONDS, events, children)
            write_json(out / "sdk-result.json", result)
    finally:
        rows = json.loads(profile.read_bytes())
        for plugin in rows[-1]["insert"]:
            if plugin["id"] == "mcp-client":
                del plugin["config"]["headers"]
        write_json(profile, rows)

    steps = model_steps(out)
    try:
        audit_result = audit(out, root, config, roster)
    except (KeyError, ValueError, OSError, TypeError) as error:
        return Delivery(reason=result["finish_reason"] or "no_terminal", session_id=root,
                        answer=result["answer"], model_steps=steps, delegation_verified=False,
                        error=f"Role audit failed: {error}")
    write_json(out / "role-audit.json", audit_result)
    return Delivery(reason=result["finish_reason"] or "no_terminal",
                    session_id=root, answer=result["answer"], model_steps=steps,
                    aligned_tools=audit_result["aligned_tools"],
                    preset_selection_verified=audit_result["preset_selection_verified"],
                    delegation_verified=audit_result["delegation_verified"])
