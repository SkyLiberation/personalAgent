"""Run the Gaia2 application world through the production Conversation Web entry."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
import json
from pathlib import Path
from urllib.parse import quote, urlsplit
from uuid import uuid4

from pydantic import TypeAdapter

from evals.conversation_http import (
    EVAL_PROFILE, EvalSession, EvalTurnRequest, WebProfile, WebSettingsSnapshot, product, request, submit_input, turn_path, wait_for_product,
)
from evals.longDS.run_longds_harness import write_record
from evals.mcp_harness_profile import OUTPUT_LIMIT, ModelSettings, RunBudget
from evals.Toolathlon.runner import container, postgres_url, product_environment
from personal_agent.adapters.web.routes.conversation import ObservedTurnResponse
from personal_agent.application.conversation.models import CommittedUsage, ConversationSessionSummary
from personal_agent.application.conversation.session_goal_tools import SESSION_GOAL_TOOLS
from personal_agent.application.conversation.session_inbox import SessionInputReceipt
from personal_agent.capabilities.inventory import RuntimeCapabilityInventory
from personal_agent.plugins.mcp.client.infra.rpc import MCPJsonRpcClient
from personal_agent.kernel.config_models import MCPServerConfig, MCPToolConfig, ModelCapacityConfig
from personal_agent.kernel.mcp_names import mcp_tool_name


TURN_BUDGET = RunBudget(max_model_steps=64, max_total_tokens=1_600_000)
PROFILE = ("conversation_control", "extensions")
LOCAL_TOOLS = SESSION_GOAL_TOOLS | {
    "todo_write", "control_request_clarification", "control_report_turn_status", "control_restrict_execution",
    "exit_plan_mode",
}
PROVIDER_FAILURE_STAGES = {"application_configuration", "application_dependency", "model_selection", "provider_request"}


def world_config(endpoint: str, output: Path) -> MCPServerConfig:
    if urlsplit(endpoint).hostname != "127.0.0.1":
        raise ValueError("Gaia2 工具必须使用本次模拟世界的本机地址")
    server = MCPServerConfig(server_id="gaia2", endpoint=endpoint, timeout_seconds=90)
    client = MCPJsonRpcClient(server)
    try:
        tools = client.list_tools()
    finally:
        client.close()
    if not tools:
        raise ValueError("模拟世界没有发布工具")
    write_record(output / "mcp-tools.json", [tool.raw for tool in tools])
    mappings = []
    for tool in tools:
        read_only = (tool.raw.get("annotations") or {}).get("readOnlyHint")
        if type(read_only) is not bool:
            raise ValueError(f"Gaia2 缺少工具的读写声明 {tool.name}")
        effect = "read" if read_only else "write"
        # ARE's wait and inbox operations can advance simulation state or consume messages.
        # Preserve their official read classification without allowing automatic replays.
        mappings.append(MCPToolConfig(
            remote_name=tool.name, business_effect=effect, concurrency="exclusive", retry_safe=False,
            permission_scope=f"gaia2:{effect}", side_effects=("read_local" if read_only else "write_local",),
            timeout_seconds=90,
        ))
    write_record(output / "mcp-permissions.json", [tool.model_dump(mode="json") for tool in mappings])
    return server.model_copy(update={"tools": tuple(mappings)})


@dataclass
class PersonalHost:
    output: Path
    base: str
    owner: str = field(repr=False)
    model: str
    expected_tools: frozenset[str]
    session_id: str = field(init=False)

    def __post_init__(self) -> None:
        self.session_id = EvalSession().create(self.base, self.owner)
    request_id: str = field(default_factory=lambda: uuid4().hex)

    def submit(self, prompt: str) -> dict:
        body = EvalTurnRequest(session_id=self.session_id, text=prompt,
                               client_request_id=self.request_id)
        write_record(self.output / "request.json", body.model_dump(mode="json"))
        response = submit_input(self.base, self.session_id, body, api_key=self.owner, timeout=15)
        response.raise_for_status()
        receipt = SessionInputReceipt.model_validate_json(response.content)
        if (receipt.session_id, receipt.client_request_id) != (self.session_id, self.request_id):
            raise ValueError("Web 返回了其他请求的回执")
        data = receipt.model_dump(mode="json")
        write_record(self.output / "input-receipt.json", data)
        return data

    def observe(self) -> dict[str, list[dict]]:
        summaries = TypeAdapter(tuple[ConversationSessionSummary, ...]).validate_python(
            request(self.base, "/api/sessions", api_key=self.owner, timeout=15))
        observed = {}
        for session in summaries:
            path = f"/api/sessions/{quote(session.session_id, safe='')}/turns"
            turns = TypeAdapter(tuple[ObservedTurnResponse, ...]).validate_python(
                request(self.base, path, api_key=self.owner, timeout=30))
            observed[session.session_id] = [turn.model_dump(mode="json") for turn in turns]
        return observed

    def collect(self) -> dict:
        sessions = self.observe()
        write_record(self.output / "observed-sessions.json", sessions)
        usages = []
        failures = set()
        for turns in sessions.values():
            for turn in turns:
                trace = request(self.base, turn_path(turn["turn_id"]), api_key=self.owner, timeout=30)
                write_record(self.output / f'{turn["turn_id"]}.trace.json', trace)
                usages.append(CommittedUsage.model_validate(trace["usage"]))
                failure = trace.get("failure")
                if failure and failure["failure_stage"] in PROVIDER_FAILURE_STAGES:
                    failures.add(failure["reason_code"])
        wire = self._wire_audit(failures)
        result = {
            "session_id": self.session_id, "sessions": sessions, "wire_requests": wire,
            "eligible": not failures, "reason": ", ".join(sorted(failures)) or None,
            "usage": {
                "model_turns": sum(row.model_turns for row in usages), "tool_calls": sum(row.tool_calls for row in usages),
                "total_tokens": sum(row.total_tokens for row in usages) if usages and
                    all(row.provider_usage_complete for row in usages) else None,
            },
        }
        write_record(self.output / "delivery.json", result)
        return result

    def _wire_audit(self, failures: set[str]) -> list[dict]:
        wire = []
        sdk = self.output / "sdk"
        paths = sorted(sdk.glob("*.http.request.json"), key=lambda path: path.stat().st_mtime_ns)
        if not paths:
            failures.add("no_model_request")
        for path in paths:
            body = json.loads(path.read_bytes())
            names = {tool["function"]["name"] for tool in body.get("tools", ())}
            limit = body.get("max_completion_tokens", body.get("max_tokens"))
            response = path.with_name(path.name.replace(".request.json", ".response.json"))
            transport = json.loads(response.read_bytes()) if response.is_file() else {}
            status = transport.get("status_code")
            if status != 200:
                failures.add(f"provider_http_{status}" if status else "provider_response_unavailable")
            if body["model"] != self.model or limit is None or limit > OUTPUT_LIMIT:
                failures.add("model_or_output_mismatch")
            # A subsequent native plan or read-only restriction can narrow the action surface.
            # Only the original decision must start with the whole authorized application catalog.
            if not wire and (self.expected_tools - names or limit != OUTPUT_LIMIT
                             or body.get("reasoning_effort") != "medium"):
                failures.add("initial_request_mismatch")
            local_names = names - self.expected_tools
            unexpected = local_names - LOCAL_TOOLS - {name for name in local_names if name.startswith("schedule_")}
            if unexpected:
                failures.add("unexpected_model_tools")
            wire.append({
                "request": path.name, "model": body["model"], "output_limit": limit, "http_status": status,
                "reasoning_effort": body.get("reasoning_effort"),
                "native_controls": sorted(local_names - unexpected),
                "missing": sorted(self.expected_tools - names), "unexpected": sorted(unexpected),
            })
        return wire


@contextmanager
def personal_session(output: Path, endpoint: str, model_env: Path) -> Iterator[PersonalHost]:
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if (output / "product-data").exists() or (output / "web.port").exists():
        raise FileExistsError(f"评测需要干净的会话目录 {output}")
    config = world_config(endpoint, output)
    expected = frozenset(mcp_tool_name(config.server_id, tool.remote_name) for tool in config.tools)
    if len(expected) != len(config.tools):
        raise ValueError("Gaia2 工具转换后的模型名称发生冲突")
    with container("pgvector/pgvector:pg17", "-p", "127.0.0.1::5432", "-e", "POSTGRES_PASSWORD=toolathlon",
                   "--tmpfs", "/var/lib/postgresql:rw,size=256m") as db:
        env = product_environment(output, postgres_url(db), [config.model_dump(mode="json")], model_env)
        model = ModelSettings.from_env(env)
        capacity = ModelCapacityConfig.model_validate_json(env["STRUCTURED_MODEL_CAPACITY"])
        if capacity.max_output_tokens < OUTPUT_LIMIT:
            raise ValueError("模型容量低于双方约定的输出额度")
        env.update(
            STRUCTURED_MODEL_CAPACITY=capacity.model_copy(update={"max_output_tokens": OUTPUT_LIMIT}).model_dump_json(),
            PERSONAL_AGENT_PROMPT_LANGUAGE="en", PERSONAL_AGENT_DEFERRED_WORK="{}",
            PERSONAL_AGENT_CONVERSATION_TOOLS=json.dumps({"enabled_groups": PROFILE}),
            PERSONAL_AGENT_POLICY_DENY_SCOPES="network:read", PERSONAL_AGENT_SESSION_MODEL_ROUTES="[]",
            PERSONAL_AGENT_INTERACTION_MAX_MODEL_TURNS=str(TURN_BUDGET.max_model_steps),
            PERSONAL_AGENT_INTERACTION_MAX_TOTAL_TOKENS=str(TURN_BUDGET.max_total_tokens),
            PERSONAL_AGENT_INTERACTION_MAX_TOOL_CALLS="unlimited", PERSONAL_AGENT_INTERACTION_MAX_CONCURRENCY="1",
            PERSONAL_AGENT_E2E_TRACE_DIR=str(output / "e2e"), PERSONAL_AGENT_PRODUCT_EVIDENCE_DIR=str(output / "product"),
        )
        owner = env["PERSONAL_AGENT_WEB_OWNER_KEY"]
        with product(output, env, sdk_directory=output / "sdk", session_goal_enabled=True) as (base, process):
            if not wait_for_product(base, process, 60):
                raise RuntimeError("正式 Web 进程未启动")
            inventory = RuntimeCapabilityInventory.model_validate(
                request(base, "/api/capabilities/inventory", api_key=owner, timeout=30))
            actual = frozenset(tool.local_tool_name for tool in inventory.mcp_connectors if tool.discovery_state == "discovered")
            settings = WebSettingsSnapshot.model_validate_json((output / "web-settings.json").read_bytes())
            budget = settings.budget
            if (actual != expected or not settings.session_goal_enabled or settings.observers or settings.profile != WebProfile.capture(EVAL_PROFILE)
                    or settings.conversation_tools.enabled_groups != PROFILE or settings.structured.model != model.model
                    or settings.structured.provider_host != urlsplit(model.base_url).hostname
                    or (budget.max_model_turns, budget.max_total_tokens, budget.max_concurrency, budget.max_tool_calls)
                    != (TURN_BUDGET.max_model_steps, TURN_BUDGET.max_total_tokens, 1, None)):
                raise ValueError("正式 Web 工具目录、配置或预算与预定条件不符")
            write_record(output / "mcp-registered.json",
                         [tool.model_dump(mode="json") for tool in inventory.mcp_connectors])
            host = PersonalHost(output, base, owner, model.model, expected)
            if host.observe():
                raise ValueError("正式 Web 的初始会话列表非空")
            yield host
