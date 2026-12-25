"""Translate the pinned MS-Eval spec roster to DSH's native spawn presets."""

import ast
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
import shutil

import yaml

from evals.deepseek_runtime import KEY_ENV
from evals.longDS.run_longds_harness import write_record
from evals.mcp_harness_profile import ModelSettings, model_provider
from personal_agent.kernel.config_models import MCPServerConfig

from .gateway import WORKSPACE


ROSTER = (
    "plan", "academic-literature-researcher", "web-domain-researcher", "enterprise-data-analyst",
    "financial-market-analyst", "office-report-builder", "external-workflow-operator",
)
CONTROLS = ("subagent", "send_message", "wait_agent", "list_agents")
VERSION = "0.2.3-alpha.4"
SPILL_INLINE_TOKENS = 12_500
SUBCALL_CONCURRENCY = 1
NODE_API = False
NATIVE_IMAGE = f"personal-agent-ms-native:{VERSION}-ms4c1bbd3-rg16"
NATIVE_PERMISSIONS = {
    "bash": "mcp__local__python_execute",
    "read": "mcp__filesystem__read_file",
    "write": "mcp__filesystem__write_file",
    "edit": "mcp__filesystem__edit_file",
}
NATIVE_TOOLS = frozenset(NATIVE_PERMISSIONS)


@dataclass(frozen=True)
class Role:
    name: str
    description: str
    persona: str
    tools: tuple[str, ...]


def roles(gym: Path, server: str, tools: list[str]) -> tuple[Role, ...]:
    directory = gym / "kimi_harness/assets/subagents_spec"
    # Read only the upstream literal patterns. Never execute the Kimi runner.
    module = ast.parse((gym / "kimi_harness/kimi_main.py").read_text(encoding="utf-8"))
    patterns = {statement.targets[0].id: ast.literal_eval(statement.value)
                for statement in module.body if isinstance(statement, ast.Assign)
                and isinstance(statement.targets[0], ast.Name) and statement.targets[0].id.startswith("READONLY_TOOL_")}
    allow = [f"*{verb}*" for verb in patterns["READONLY_TOOL_VERBS"]]
    allow.extend(f"{verb}_*" for verb in patterns["READONLY_TOOL_PREFIX_ONLY_VERBS"])
    allow.extend(patterns["READONLY_TOOL_EXTRA_GLOBS"])
    inventory = {remote: "mcp__" + remote for remote in tools}
    read_only = {official for remote, official in inventory.items()
                 if any(fnmatchcase(remote.split("__", 1)[1], pattern) for pattern in allow)
                 and not any(fnmatchcase(official, pattern) for pattern in patterns["READONLY_TOOL_DENY_PATTERNS"])}
    roster = []
    for name in ROSTER:
        raw = (directory / f"{name}.md").read_text(encoding="utf-8")
        _, front, body = raw.split("---", 2)
        info = yaml.safe_load(front)
        if info["name"] != name or not body.strip() or not info["description"]:
            raise ValueError(f"Invalid MS-Eval profile {name}")
        allowed = read_only if name == "plan" else set(info["tools"]) - set(info["disallowedTools"])
        visible = {f"mcp__{server}__{remote}" for remote, official in inventory.items() if official in allowed}
        if name != "plan":
            visible.update(tool for tool, permission in NATIVE_PERMISSIONS.items() if permission in allowed)
        roster.append(Role(name, info["description"], body.strip(), tuple(sorted(visible))))
    return tuple(roster)


def write_profile(directory: Path, root: str, model: ModelSettings, config: MCPServerConfig,
                  roster: tuple[Role, ...]) -> Path:
    directory.mkdir()
    shutil.copyfile(Path(__file__).with_name("roles.mjs"), directory / "roles.mjs")
    catalog = "\n".join(
        f"- {r.name}: {r.description} 本环境可用工具为 {', '.join(r.tools) or '无'}。" for r in roster
    )
    lead = (
        "按用户要求完成交付。需要委派时调用 subagent，明确填写 agent_preset，给出独立完整的子任务、"
        "必要上下文和交付约束。子会话共享题目工作区，不继承对话。核对结果后再交付。"
        "只使用当前环境实际开放的工具。\n" + catalog
    )
    def plugin(key: str, **settings) -> dict:
        return {"id": key, "name": f"@deepseek-ai/dsh-{key}", "config": settings}

    rows = [
        *({"id": key, "disabled": True} for key in (
            "llm-deepseek", "filesystem", "persistent-bash", "persistent-pwsh",
            "terminal-bash", "terminal-pwsh", "mcp-resources", "tool-registry-native",
        )),
        {"id": "sandbox", "config": {
            "runnerCommand": ["/usr/bin/bwrap", "--unshare-net", "--unsetenv", KEY_ENV],
            "runnerFailureSignatures": ["bwrap:"],
        }},
        {"id": "sandbox-policy", "config": {"mode": "workspace-write", "workspaceRoot": WORKSPACE}},
        {"id": "working-directory", "config": {"defaultDirectory": WORKSPACE}},
        {"id": "tool-fs", "config": {"read": True, "write": True, "edit": True,
                                     "readImage": False, "applyPatch": False}},
        {"id": "sessions", "config": {"root": "/dsh-records/sessions", "compression": "none"}},
        {"id": "system-prompt", "config": {"personaPrefix": lead, "includeRuntimeContext": False}},
        {"id": "agent-loop", "config": {"maxParallelToolCalls": 1}},
        {"insert": [
            plugin("fs-sandbox"),
            plugin("ptc-runtime-node", disableNodeApi=not NODE_API),
            plugin("tool-registry-ptc", maxParallelSubCalls=SUBCALL_CONCURRENCY),
            plugin("spill-local", root="/dsh-records/spills"),
            plugin("spill-policy", maxInlineTokens=SPILL_INLINE_TOKENS),
            plugin("shell-env"),
            plugin("bash-sandbox", cwd=WORKSPACE, timeoutMs=60_000, maxTimeoutMs=60_000),
            plugin("tool-bash", enableRunInBackground=False, promoteOnTimeout=False),
            plugin("llm-pi-ai", providers={"mseval-model": model_provider(model, output_limit=None)}),
            plugin("mcp-client", serverName=config.server_id, transport="streamable-http",
                   url=config.endpoint.replace("127.0.0.1", "host.docker.internal"),
                   headers=dict(config.headers), toolCallTimeoutMs=config.timeout_seconds * 1000,
                   toolLoading="eager", failOnStartupError=True),
            plugin("session-query"),
            plugin("agent-preset-registry"),
            *({"id": f"role-{r.name}", "name": "@deepseek-ai/dsh-agent-preset",
               "config": {"id": r.name, "description": r.description,
                          "plugins": [plugin("persona", prefix=r.persona, includeRuntimeContext=False)]}}
              for r in roster),
            plugin("subagent"),
            plugin("subagent-spawn-in-process", providerName="spawn"),
            plugin("tool-subagent-control", interrupt=False),
            {**plugin("tool-subagent", provider="spawn", toolName="subagent", maxDepth=1,
                      allowedAgentPresets=list(ROSTER)), "inject": ["agentPresets"]},
            {"id": "ms-eval", "name": "/dsh-config/roles.mjs", "config": {
                "root": root, "roles": {r.name: r.tools for r in roster},
            }},
        ]},
    ]
    path = directory / "cordis.json"
    write_record(path, rows)
    return path
