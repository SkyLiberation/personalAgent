"""Collect one answer through each agent's normal conversation entry."""

from __future__ import annotations

from collections.abc import Callable
from importlib import import_module
import json
from pathlib import Path
import subprocess
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from pydantic import BaseModel

from evals.conversation_http import (
    EVAL_PROFILE, EvalSession, EvalTurnRequest, WebProfile, WebSettingsSnapshot, submit_session_input,
    turn_path, wait_for_product, wait_for_session,
)
from evals.deepseek_runtime import native_runtime
from evals.linux_product import linux_product
from evals.run_deepseek_harness import CHECKOUT, SDK_SOURCE
from evals.Toolathlon.runner import container, postgres_url, product_environment
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.kernel.config_models import DeferredWorkConfig, InteractionLoopConfig, MCPServerConfig, Profile
from personal_agent.kernel.mcp_names import mcp_tool_name

from . import personal_audit
from .evidence import audit, model_steps
from .gateway import WORKSPACE
from .presets import VERSION, Role, write_profile

comparison = import_module("evals.BrowseComp-Plus.agents")
ModelSettings = comparison.ModelSettings
SERVER_ID = "mseval"
PERSONAL_TIMEOUT_SECONDS = 30 * 60
DSH_TIMEOUT_SECONDS = 90 * 60
OUTPUT_TOKENS = 32768
DEFERRED = DeferredWorkConfig(local_agents=True, deadline_seconds=PERSONAL_TIMEOUT_SECONDS)
RUN_BUDGET = comparison.RunBudget(max_model_steps=160, max_total_tokens=8_000_000)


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
    tools = tuple(name for name in EVAL_PROFILE.tool_plugins if name != "tool-registry-native")
    return Profile(plugins=(*plugins, "dynamic-role"), tool_plugins=("tool-registry-ptc", "ptc-runtime-node", *tools))


def personal(prompt: str | None, out: Path, config: MCPServerConfig, model_env: Path,
             model: ModelSettings, profile: Profile, *, image: str, volume: str) -> Delivery | None:
    opening = EvalSession()
    session = opening.session_id
    with container("paradedb/paradedb:latest", "-p", "127.0.0.1::5432", "-e", "POSTGRES_PASSWORD=toolathlon",
                   "--tmpfs", "/var/lib/postgresql:rw,size=256m") as database:
        # Linux execve limits each inherited variable to 128 KiB on 4 KiB pages.
        connector = config.model_dump(mode="json", exclude_defaults=True)
        connector["endpoint"] = connector["endpoint"].replace("127.0.0.1", "host.docker.internal")
        db_url = postgres_url(database).replace("@127.0.0.1:", "@host.docker.internal:")
        env = product_environment(out, db_url, [connector], model_env)
        mcp = json.loads(env["PERSONAL_AGENT_MCP_SERVERS"])
        env["PERSONAL_AGENT_MCP_SERVERS"] = json.dumps(mcp, separators=(",", ":"))
        auth = env["PERSONAL_AGENT_WEB_OWNER_KEY"]
        env.pop("PERSONAL_AGENT_INTERACTION_MAX_AGENT_CALLS", None)
        env.update(
            PERSONAL_AGENT_PROFILE=profile.model_dump_json(),
            PERSONAL_AGENT_DEFERRED_WORK=DEFERRED.model_dump_json(exclude_unset=True),
            PERSONAL_AGENT_ANSWER_RESULT="{}",
            PERSONAL_AGENT_CONVERSATION_TOOLS=json.dumps({"enabled_groups": [
                "conversation_control", "extensions", "delegation", "bash", "files_and_artifacts",
            ]}),
            PERSONAL_AGENT_INTERACTION_MAX_CONCURRENCY="1",
        )
        if "budget" in profile.plugins:
            env.update(
                PERSONAL_AGENT_INTERACTION_MAX_MODEL_TURNS=str(RUN_BUDGET.max_model_steps),
                PERSONAL_AGENT_INTERACTION_MAX_TOTAL_TOKENS=str(RUN_BUDGET.max_total_tokens),
                PERSONAL_AGENT_INTERACTION_MAX_TOOL_CALLS="unlimited",
            )
        with linux_product(out, env, session, timeout=PERSONAL_TIMEOUT_SECONDS, image=image,
                           volume=volume, root=WORKSPACE) as (base, process, _):
            if not wait_for_product(base, process, 60):
                raise RuntimeError("PersonalAgent Web exited before readiness")
            if "Native Bash sandbox runner unavailable" in (out / "web.log").read_text("utf-8"):
                raise RuntimeError("Native Bash sandbox runner unavailable")
            settings = WebSettingsSnapshot.model_validate_json((out / "web/web-settings.json").read_bytes())
            if settings.budget.max_concurrency != 1:
                raise ValueError("PersonalAgent selected a different tool concurrency")
            if "budget" in profile.plugins and (
                settings.budget.max_model_turns, settings.budget.max_total_tokens, settings.budget.max_tool_calls,
            ) != (RUN_BUDGET.max_model_steps, RUN_BUDGET.max_total_tokens, None):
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
                required = {"start_role_agent", "send_to_agent", "close_agent", "await_results"}
                if "start_agent" in available or not required <= available:
                    raise ValueError("动态角色预设须只开放角色启动，并保留续发、关闭和等待工具")
                if missing := {"bash", "workspace_read"} - available:
                    raise ValueError(f"Missing native workspace tools: {sorted(missing)}")
                if set(preset["mcp_tools"]) != {mcp_tool_name(config.server_id, t.remote_name) for t in config.tools}:
                    raise ValueError("Incomplete MCP inventory")
                if prompt is None:
                    return None
                opening.create(base, auth)
                body = EvalTurnRequest(session_id=session, text=prompt, client_request_id=uuid4().hex)
                write_json(out / "request.json", body.model_dump(mode="json"))
                deadline = monotonic() + PERSONAL_TIMEOUT_SECONDS
                receipt = submit_session_input(base, body, timeout=30, api_key=auth)
                write_json(out / "input-receipt.json", receipt.model_dump(mode="json"))
                idle = wait_for_session(base, receipt, timeout=deadline - monotonic(), api_key=auth)
                write_json(out / "session-wait.json", idle.model_dump(mode="json"))
                response = client.get(turn_path(idle.turn_id), timeout=150).raise_for_status()
                trace = InteractionTrace.model_validate_json(response.content)
                if (trace.session_id, trace.turn_id) != (session, idle.turn_id):
                    raise ValueError("Web 轨迹与空闲回执的会话或轮次不匹配")
                (out / "turn-trace.json").write_bytes(response.content)
    steps = sum(1 for _ in (out / "sdk").glob("*.http.request.json"))
    expected = {mcp_tool_name(config.server_id, tool.remote_name) for tool in config.tools}
    expected.update(f"tool_{name}" for name in required | {"bash"})
    return _audited_delivery(
        out, Delivery(reason=idle.disposition, session_id=session, answer=idle.answer, model_steps=steps),
        lambda: personal_audit.audit(out, required=expected),
    )


def _audited_delivery(out: Path, delivery: Delivery, inspect: Callable[[], dict]) -> Delivery:
    try:
        report = inspect()
    except (KeyError, ValueError, OSError, TypeError) as error:
        delivery.error = f"Role audit failed: {error}"
        delivery.delegation_verified = False
        return delivery
    write_json(out / "role-audit.json", report)
    delivery.aligned_tools = report["aligned_tools"]
    delivery.preset_selection_verified = report["preset_selection_verified"]
    delivery.delegation_verified = report["delegation_verified"]
    return delivery


def deepseek(prompt: str | None, out: Path, config: MCPServerConfig, model: ModelSettings,
             provider_key: str, image: str, roster: tuple[Role, ...], *, workspace_mount: str) -> Delivery | None:
    root = uuid4().hex
    revision = subprocess.check_output(("git", "-C", str(CHECKOUT), "rev-parse", "HEAD"), text=True).strip()
    write_json(out / "identity.json", {"root": root, "sdk_revision": revision})
    profile = write_profile(out / "profile", root, model, config, roster)
    records = out / "runtime-records"
    try:
        with native_runtime(out, profile, SDK_SOURCE, image=image, workspace=WORKSPACE,
                            mounts=(workspace_mount,),
                            provider="mseval-model", model=model.model, provider_key=provider_key,
                            output_limit=None, timeout=DSH_TIMEOUT_SECONDS, memory_mb=1024,
                            expected_version=VERSION) as (driver, _):
            # File tools can read the runtime config. Remove the gateway token before the first turn.
            redact_gateway_token(profile)
            observed = json.loads((records / "ptc-runtime.json").read_bytes())
            if observed["entries"] != ["run_code"] or not observed["runtime"] or not observed["spill"]:
                raise ValueError("DSH PTC runtime or spill storage missing")
            registered = json.loads((records / "registry.json").read_bytes())
            if {r["id"] for r in registered if not r.get("broken")} != {r.name for r in roster}:
                raise ValueError("DSH failed to load the full MS-Eval roster")
            if prompt is None:
                return None
            from evals.SwarmBench.sdk_episode import collect_tree
            with (out / "events.jsonl").open("w", encoding="utf-8", buffering=1) as events, \
                    (out / "children.jsonl").open("w", encoding="utf-8", buffering=1) as children:
                result = collect_tree(driver.client, root, prompt, DSH_TIMEOUT_SECONDS, events, children)
            write_json(out / "sdk-result.json", result)
    finally:
        redact_gateway_token(profile)

    return _audited_delivery(
        out, Delivery(reason=result["finish_reason"] or "no_terminal", session_id=root,
                      answer=result["answer"], model_steps=model_steps(out)),
        lambda: audit(out, root, config, roster),
    )


def redact_gateway_token(profile: Path) -> None:
    rows = json.loads(profile.read_bytes())
    for plugin in rows[-1]["insert"]:
        if plugin["id"] == "mcp-client" and "headers" in plugin["config"]:
            del plugin["config"]["headers"]
            write_json(profile, rows)
