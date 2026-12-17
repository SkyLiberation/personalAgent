"""Translate the pinned MS-Eval spec roster to DSH's native spawn presets."""

import ast
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
import shutil

import yaml

from evals.longDS.run_longds_harness import write_record
from evals.mcp_harness_profile import ModelSettings, RunBudget, model_provider
from personal_agent.kernel.config_models import MCPServerConfig


ROSTER = (
    "plan", "academic-literature-researcher", "web-domain-researcher", "enterprise-data-analyst",
    "financial-market-analyst", "office-report-builder", "external-workflow-operator",
)
CONTROLS = ("subagent", "send_message", "wait_agent", "list_agents")
VERSION = "0.2.3-alpha.4"
HARNESS_IMAGE = f"personal-agent-swarmbench-sdk:{VERSION}"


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
        visible = tuple(sorted(
            f"mcp__{server}__{remote}" for remote, official in inventory.items()
            if official in allowed
        ))
        roster.append(Role(name, info["description"], body.strip(), visible))
    return tuple(roster)


def write_profile(directory: Path, root: str, model: ModelSettings, config: MCPServerConfig,
                  roster: tuple[Role, ...], budget: RunBudget) -> Path:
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
            "llm-deepseek", "tool-fs", "persistent-bash", "persistent-pwsh",
            "terminal-bash", "terminal-pwsh", "mcp-resources",
        )),
        {"id": "sessions", "config": {"root": "/dsh-records/sessions", "compression": "none"}},
        {"id": "system-prompt", "config": {"personaPrefix": lead, "includeRuntimeContext": False}},
        {"id": "agent-loop", "config": {"maxParallelToolCalls": 1}},
        {"insert": [
            plugin("llm-pi-ai", providers={"mseval-model": model_provider(model)}),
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
            plugin("subagent", maxActiveSubagents=2),
            plugin("subagent-spawn-in-process", providerName="spawn"),
            plugin("tool-subagent-control", interrupt=False),
            {**plugin("tool-subagent", provider="spawn", toolName="subagent", maxDepth=1,
                      allowedAgentPresets=list(ROSTER)), "inject": ["agentPresets"]},
            {"id": "ms-eval", "name": "/dsh-config/roles.mjs", "config": {
                "root": root, "roles": {r.name: r.tools for r in roster}, "budget": budget.model_dump(),
            }},
        ]},
    ]
    path = directory / "cordis.json"
    write_record(path, rows)
    return path
