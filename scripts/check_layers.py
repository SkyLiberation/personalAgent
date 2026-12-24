#!/usr/bin/env python
"""Fail-closed package dependency gate for the personal_agent architecture."""

from __future__ import annotations

import argparse
import ast
import json
import os
import sys
from collections import defaultdict
from importlib.util import resolve_name
from pathlib import Path

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG_ROOT = os.path.join(REPO_ROOT, "src", "personal_agent")
ROOT_PKG = "personal_agent"
# Skill scripts are shipped as data and enter the Agent only through the sandbox.
BUNDLED_SKILL_ASSETS = "bundled_skills"

# Direct dependencies only. Transitive reachability is deliberately not copied
# into every row: adding an edge requires an explicit architecture decision.
ALLOWED_DEPENDENCIES: dict[str, frozenset[str]] = {
    "kernel": frozenset(),
    "capabilities": frozenset({"kernel"}),
    "runtime": frozenset({"capabilities", "kernel"}),
    "application": frozenset({"capabilities", "kernel"}),
    "infra": frozenset({"application", "capabilities", "kernel", "runtime"}),
    "tools": frozenset({"application", "capabilities", "infra", "kernel"}),
    "governance": frozenset({"capabilities", "kernel", "runtime", "tools"}),
    "agents": frozenset({"capabilities", "governance", "infra", "kernel", "runtime"}),
    "orchestration": frozenset({
        "agents", "application", "capabilities", "governance",
        "infra", "kernel", "runtime", "tools",
    }),
    "adapters": frozenset({
        "application", "infra", "kernel", "orchestration", "tools"
    }),
}


# A plugin groups related code, not privileges. Apply the same dependency
# graph to its factories, application logic and physical adapters.
def layer(module: str) -> str:
    package, *path = module.split(".")
    if package != "plugins":
        return package
    if path[:2] == ["mcp", "client"] and len(path) > 2 and path[2] in {"source", "tools", "results"}:
        return "tools"
    if path[:2] in (["llm", "providers"], ["llm", "retry"]):
        return "infra"
    if len(path) <= 2 or path[2] in {"plugin", "host"}:
        return "orchestration"
    return "infra" if path[2] == "infra" else "application"


def modules(package: str, *names: str) -> set[str]:
    return {f"{package}.{name}" for name in names}


JSONL_PLUGIN = "plugins.session.session_persistence_jsonl"

SDK_FREE = modules("plugins.llm.llm.infra", "chat_protocol", "observation", "prepared_call", "runtime") | {
    "orchestration.standalone_models", "plugins.llm.llm.plugin",
}


def forbidden_imports(root: Path) -> dict[str, set[str]]:
    """Individual boundaries inside a layer, using names relative to personal_agent."""
    conversation = "application.conversation"
    agent = "plugins.core.agent"
    loop = "plugins.core.agent_loop"
    tools = "plugins.core.tools"
    llm = "plugins.llm.llm.infra"
    views = "plugins.session.session_projection"
    turn_owners = modules(
        conversation, "goal_rounds", "session_goal", "session_goal_tools", "todo", "todo_tools", "plan_mode",
        "plan_mode_tools", "skill_tool", "file_tools", "research_delivery", "workspace_changes",
        "mcp_approvals", "bash_authorization",
    )
    execution = modules(tools, "batch", "execution", "step")
    drivers = modules(agent, "registry", "lifecycle")
    decisions = modules(loop, "turn_loop", "decision_request", "model_decision")
    service = "application.conversation.service"
    prompt = "plugins.core.system_prompt.assembly"
    journal = "plugins.core.session_data.journal"
    invocations = "plugins.core.session_data.model_invocations"
    resource_policy = "application.conversation.resource_policy"
    rules: dict[str, set[str]] = defaultdict(set)

    # The driver coordinates typed services. Concrete features stay with their owners.
    rules[service] |= decisions | drivers | {f"{agent}.events", f"{tools}.batch", f"{tools}.execution"}
    rules[f"{conversation}.task_context"] |= execution | {f"{tools}.session_tools"}
    rules[f"{tools}.session_tools"] |= decisions | modules(tools, "batch", "execution")
    rules[f"{loop}.decision_request"] |= execution | {f"{tools}.control_tools"}
    rules[f"{loop}.model_decision"] |= execution | {
        f"{tools}.control_tools", invocations, prompt, f"{loop}.decision_request",
        f"{conversation}.deferred_runtime", "plugins.core.session_data.operations",
    }
    rules[f"{loop}.requests"] |= turn_owners | {
        f"{loop}.model_decision", f"{loop}.turn_loop", f"{tools}.batch", service, f"{agent}.registry",
    }
    rules[f"{loop}.turn_loop"] |= turn_owners | drivers | {
        prompt, invocations, f"{conversation}.execution_time", resource_policy, f"{tools}.batch", f"{tools}.execution",
    }
    rules[f"{agent}.events"] |= turn_owners | drivers | {
        prompt, "plugins.core.system_prompt.sections", resource_policy, f"{loop}.turn_policy", f"{loop}.requests",
    }
    rules[f"{agent}.identity"] |= turn_owners | drivers | {f"{agent}.events", service, f"{loop}.turn_loop"}
    rules[f"{agent}.lifecycle"] |= turn_owners | decisions | {service, f"{loop}.model_calls"}
    rules[f"{agent}.registry"] |= turn_owners | {service, f"{loop}.turn_loop", f"{agent}.events", f"{agent}.lifecycle"}
    rules[prompt] |= modules(agent, "events", "registry") | {
        service, f"{loop}.decision_request", f"{loop}.turn_loop", f"{conversation}.model_actions", f"{tools}.requests",
    }
    rules["plugins.core.system_prompt.sections"] |= modules(agent, "events", "registry") | {prompt}
    rules[f"{conversation}.model_actions"] |= {f"{conversation}.file_tools", "application.workspace.files", f"{tools}.requests"}
    rules["plugins.llm.llm.driver_models"] |= modules(loop, "model_calls", "requests", "turn_loop") | {
        invocations, f"{agent}.lifecycle",
    }
    rules[f"{loop}.model_calls"] |= modules(conversation, "bash_authorization", "research_delivery") | {
        "application.bash_execution.models",
    }
    controls = modules(conversation, "todo", "todo_tools", "plan_mode", "user_questions")
    rules[f"{tools}.batch"] |= controls | {f"{loop}.model_calls", f"{conversation}.mcp_approvals", "plugins.subagent.delegation.controls"}
    rules[f"{loop}.step_settlement"] |= controls
    rules[f"{conversation}.final_delivery"] |= modules(conversation, "research_delivery", "plan_mode_tools") | {
        "application.retrieval_experiment.delivery",
    }
    for source in (
        modules(loop, "turn_loop", "decision_request", "model_calls") | modules(agent, "events", "registry")
        | modules(tools, "batch", "execution") | {"plugins.core.session_data.deferred_journal", service}
        | modules(conversation, "deferred_runtime", "job_result_turns", "final_delivery")
    ):
        rules[source] |= {f"{conversation}.execution_resources", "plugins.interaction.budget"}

    # Host scheduling and driver construction go through the owning plugins.
    runtime = "orchestration.runtime"
    coordinator = f"{loop}.host.coordinator"
    loop_plugin = f"{loop}.plugin"
    agent_plugin = f"{agent}.plugin"
    for source in (runtime, loop_plugin, coordinator, "orchestration.providers", "plugins.catalog"):
        rules[source] |= modules(llm, "sdk", "catalog", "runtime", "prepared_call")
    rules[runtime] |= modules(f"{loop}.host", "inbox", "drive", "scheduler") | {
        "orchestration.goal_host", "plugins.core.tools.plugin.Tools", "orchestration.plugin_api.SessionContributions",
    }
    for source in modules("orchestration", "runtime", "capability_inventory", "deferred_tool_access"):
        rules[source] |= modules("governance", "registry", "native_registry", "gateway", "ToolGateway", "ToolExecutor") | {
            f"{tools}.execution",
        }
    rules[f"{loop}.host.scheduler"] |= {
        runtime, loop_plugin, f"{loop}.host.inbox", "orchestration.goal_host", agent_plugin,
    }
    for source in (loop_plugin, coordinator):
        rules[source].add(runtime)
    for source in (runtime, loop_plugin, "plugins.subagent.subagent_spawn.host", f"{loop}.host.drive"):
        rules[source] |= drivers
    rules[loop_plugin] |= execution | {"orchestration.agent_roles", "governance.registry", "governance.tool_registry"}
    rules[agent_plugin] |= decisions | {loop_plugin}
    rules[f"{tools}.plugin"] |= modules(conversation, "goal_rounds", "deferred_runtime") | {
        f"{loop}.model_calls", "orchestration.goal_host", "orchestration.deferred_tool_access",
        agent_plugin, "governance.native_registry",
    }
    rules[f"{tools}.step"] |= {f"{tools}.session_tools", f"{loop}.model_decision", f"{tools}.execution"}
    for source in modules("governance", "registry", "tool_registry", "gateway", "tool_pipeline", "tool_policies"):
        rules[source] |= modules("governance", "native_registry", "default_tool_policies")

    # The LLM consumes registered adapters and the request recovery port.
    model_plugins = modules("plugins.llm.providers", "openai_compatible", "deepseek", "minimax", "mimo") | {
        "plugins.llm.retry", "plugins.llm.providers",
    }
    for source in modules(llm, "sdk", "catalog", "runtime", "dispatch", "prepared_call", "chat_protocol",
                          "generation", "observation") | {"plugins.llm.llm.plugin", loop_plugin, "infra.model_providers"}:
        rules[source] |= model_plugins
    for source in modules(llm, "sdk", "chat_protocol", "observation"):
        rules[source] |= modules(llm, "runtime", "catalog", "prepared_call", "generation", "dispatch")
    rules[f"{llm}.sdk"].add(f"{llm}.chat_protocol")
    for source in SDK_FREE:
        rules[source].add(f"{llm}.sdk")
    rules[f"{llm}.catalog"] |= modules(llm, "runtime", "sdk", "prepared_call", "dispatch", "generation", "chat_protocol")
    for source in modules(loop, "model_calls", "model_decision", "requests") | {loop_plugin}:
        rules[source].add("capabilities.contracts.model.ModelRuntime")
    for source in modules(llm, "runtime", "catalog"):
        rules[source] |= {f"{loop}.model_calls", journal}

    for path in (root / "plugins/core/session_data").rglob("*.py"):
        rules[module_name(path.relative_to(root))].add("infra.storage")
    persisted = "plugins.core.session_data.persisted"
    for source in modules(persisted, "persistence", "facts", "inbox", "context_inbox", "events") | {f"{JSONL_PLUGIN}.infra.log"}:
        rules[source] |= modules(
            "plugins.core.session_data", "inputs", "steps", "transactions", "operations", "deferred_journal",
        ) | {f"{conversation}.plan_transitions"}
    rules["plugins.core.session_store.store"] |= {
        service, f"{loop}.turn_loop", f"{loop}.decision_request", f"{agent}.registry",
        f"{conversation}.turn_interactions", f"{conversation}.goal_rounds",
    }
    # Session history replay is independent of drivers, persistence and compaction policy.
    surface = "plugins.core.session.surface"
    replay = "plugins.core.session_store.surface"
    rules[surface] |= {replay, "plugins.core.session_store.store"}
    for module in (surface, replay):
        rules[module] |= decisions | drivers | {
            journal, invocations, prompt, f"{conversation}.model_history", f"{conversation}.history_compaction",
        }
    rules[f"{loop}.decision_request"] |= {replay}
    readers = modules(f"{conversation}.observation", "session_observation", "lifecycle_reader", "task_outcome")
    owners = {f"{agent}.projections", f"{loop}.projections", "plugins.core.session_store.projections"}
    for path in (root / "plugins/session/session_projection").glob("*.py"):
        rules[module_name(path.relative_to(root))] |= readers | owners | {"plugins.api.session_controller.host"}
    rules[f"{JSONL_PLUGIN}.infra.projection_cache"] |= modules(views, "registry", "replay", "state") | owners
    rules[f"{persisted}.observation"] |= modules(views, "registry", "plugin", "state") | owners
    return rules


def contains_module(directory: str) -> bool:
    """Return whether a directory tree holds at least one importable module.

    A directory that only holds ``__pycache__`` artifacts is a removed package's
    build residue, not a package. Counting it produced a phantom
    ``unknown_packages`` violation that no source change could clear.
    """
    for dirpath, dirs, files in os.walk(directory):
        dirs[:] = [name for name in dirs if name != "__pycache__"]
        if any(name.endswith(".py") for name in files):
            return True
    return False


def discover_packages() -> set[str]:
    return {
        name for name in os.listdir(PKG_ROOT)
        if os.path.isdir(os.path.join(PKG_ROOT, name))
        and not name.startswith("__")
        and name not in {BUNDLED_SKILL_ASSETS, "plugins"}
        and contains_module(os.path.join(PKG_ROOT, name))
    }


def module_name(path: Path) -> str:
    return ".".join(path.with_suffix("").parts).removesuffix(".__init__")


def imports_for(path: Path, source: str) -> set[str]:
    """Resolve absolute, relative and package-member imports before checking layers."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    package = f"{ROOT_PKG}.{source}"
    if path.name != "__init__.py":
        package = package.rpartition(".")[0]
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            imports.add(module)
            imports.update(f"{module}.{alias.name}" for alias in node.names)
    return imports


def assignments(path: Path) -> dict[str, ast.expr]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {
        target.id: node.value
        for node in tree.body if isinstance(node, ast.Assign)
        for target in node.targets if isinstance(target, ast.Name)
    }


def registration_errors(root: Path, catalog: Path, extensions: ast.Dict, domains: dict[str, tuple[str, ...]]) -> list[str]:
    """Check which PLUGIN each registration actually uses, including aliases."""
    tree = ast.parse(catalog.read_text(encoding="utf-8"))
    bindings = {
        item.asname or item.name: resolve_name("." * node.level + node.module, f"{ROOT_PKG}.plugins")
        for node in tree.body if isinstance(node, ast.ImportFrom) and node.module
        for item in node.names if item.name == "PLUGIN"
    }
    registered = {
        ast.literal_eval(key): bindings.get(value.id)
        for key, value in zip(extensions.keys, extensions.values)
        if key is not None and isinstance(value, ast.Name)
    }
    errors = []
    for domain, names in domains.items():
        for name in names:
            directory = name.replace("-", "_")
            entry = root / "plugins" / domain / directory / "plugin.py"
            if registered.get(name) != f"{ROOT_PKG}.{module_name(entry.relative_to(root))}" or not entry.is_file():
                errors.append(f"{name} must register PLUGIN from {entry.relative_to(root)}")
    return errors


def plugin_layout_errors(root: Path) -> list[str]:
    """Check plugin declarations against the deployment without importing the runtime."""
    names = ast.literal_eval(assignments(root / "kernel/config_models.py")["CORE_PLUGINS"])
    catalog = root / "plugins/catalog.py"
    declarations = assignments(catalog)
    required = {ast.literal_eval(key) for key in declarations["CORE"].keys}
    extensions = {ast.literal_eval(key) for key in declarations["EXTENSIONS"].keys if key is not None}
    errors = []
    if required != set(names):
        errors.append(f"core declaration mismatch: {sorted(required ^ set(names))}")
    if required & extensions:
        errors.append(f"duplicate core and extension names: {sorted(required & extensions)}")
    imports = imports_for(catalog, "plugins.catalog")
    sandbox = {ast.literal_eval(key) for key in declarations["SANDBOX_HOST"].keys}
    plugins = ("sandbox-policy", "sandbox-local", "bash-sandbox", "fs-sandbox")
    if sandbox != set(plugins) or sandbox & (required | extensions):
        errors.append("sandbox plugins must be installed once by the host")
    errors.extend(registration_errors(root, catalog, declarations["SANDBOX_HOST"], {"sandbox": plugins}))
    for name in ("history", "compaction-tool-result-pruner", "tool-result-spill"):
        module = f"{ROOT_PKG}.plugins.context.{name.replace('-', '_')}.plugin.PLUGIN"
        if name not in extensions or module not in imports:
            errors.append(f"missing context plugin registration: {name}")
    if "session-persistence-jsonl" not in extensions or f"{ROOT_PKG}.{JSONL_PLUGIN}.plugin.PLUGIN" not in imports:
        errors.append("session-persistence-jsonl must register the JSONL persistence plugin")
    if "mcp" not in extensions or f"{ROOT_PKG}.plugins.mcp.client.plugin.PLUGIN" not in imports:
        errors.append("mcp must register the MCP client plugin")
    if "tool-fs-search" not in extensions or f"{ROOT_PKG}.plugins.workspace.tool_fs_search.plugin.PLUGIN" not in imports:
        errors.append("tool-fs-search must register the workspace search plugin")
    errors.extend(registration_errors(root, catalog, declarations["EXTENSIONS"], {
        "subagent": ("subagent", "subagent-spawn", "subagent-external", "delegation", "agent-communication",
                     "dynamic-role", "gpt-researcher"),
        "team": ("agent-team", "tool-agent-team"),
    }))
    for name in names:
        entries = list((root / "plugins").glob(f"*/{name.replace('-', '_')}/plugin.py"))
        if len(entries) != 1:
            errors.append(f"expected one core plugin entry for {name}, found {len(entries)}")
            continue
        module = module_name(entries[0].relative_to(root))
        if f"{ROOT_PKG}.{module}.PLUGIN" not in imports:
            errors.append(f"missing core declaration import: {module}.PLUGIN")
    return errors


# The RPC adapter is shared with eval environments. Production consumers use
# only the deployment entry or the live catalog, never the wire or the renderer.
MCP_CLIENT_CONSUMERS = {
    "plugin": {"plugins.catalog", "orchestration.providers"},
    "source": {"orchestration.runtime", "plugins.workspace.changes"},
}


def build_graph(root: Path, packages: set[str]):
    adjacency: dict[str, set[str]] = defaultdict(set)
    edge_files: dict[tuple[str, str], set[str]] = defaultdict(set)
    rules = forbidden_imports(root)
    violations = []
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root)
        if len(relative.parts) == 1 or relative.parts[0] == BUNDLED_SKILL_ASSETS:
            continue
        source = module_name(relative)
        source_layer = layer(source)
        imports = imports_for(path, source)
        dependencies = {
            item.removeprefix(f"{ROOT_PKG}.") for item in imports if item.startswith(f"{ROOT_PKG}.")
        }
        forbidden = rules.pop(source, set()) & dependencies
        if source.startswith(("plugins.core.", "application.", "infra.")):
            forbidden.update(item for item in dependencies if item.startswith("plugins.api."))
        if source.startswith("plugins.api."):
            forbidden.update(item for item in dependencies if item.startswith((
                "adapters.", "infra.", "orchestration.runtime", "orchestration.service",
            )))
        if source.startswith(("plugins.core.", "application.", "plugins.subagent.subagent.")):
            for dependency in dependencies:
                if not dependency.startswith("plugins.subagent."):
                    continue
                if source.startswith("plugins.subagent.subagent.") and dependency.startswith("plugins.subagent.subagent."):
                    continue
                forbidden.add(dependency)
        # Task assignment and messaging share discovery, never each other's implementation.
        if source.startswith("plugins.team."):
            for dependency in dependencies:
                if dependency.startswith("plugins.subagent.") and not (
                    source.startswith("plugins.team.agent_team.")
                    and dependency.startswith("plugins.subagent.subagent.members")
                ):
                    forbidden.add(dependency)
                if source.startswith("plugins.team.tool_agent_team.") and dependency.startswith("plugins.team.agent_team."):
                    if dependency.split(".")[3] not in {"contracts", "service"}:
                        forbidden.add(dependency)
        if source.startswith("plugins.team.agent_team."):
            forbidden.update(item for item in dependencies if item.startswith("plugins.team.tool_agent_team"))
        if source != "plugins.catalog" and not source.startswith("plugins.team."):
            forbidden.update(item for item in dependencies if item.startswith("plugins.team."))
        # The driver and renderer consume ports. Only the catalog selects concrete policies.
        for package in ("plugins.context.compaction_tool_result_pruner", "plugins.context.tool_result_spill"):
            if not source.startswith(f"{package}.") and source != "plugins.catalog":
                forbidden.update(item for item in dependencies if item == package or item.startswith(f"{package}."))
        if not source.startswith(f"{JSONL_PLUGIN}.") and source != "plugins.catalog":
            forbidden.update(item for item in dependencies if item == JSONL_PLUGIN or item.startswith(f"{JSONL_PLUGIN}."))
        if source == "plugins.catalog":
            forbidden.update(item for item in dependencies if item.startswith(f"{JSONL_PLUGIN}.infra"))
        if not source.startswith("plugins.mcp.client."):
            for dependency in dependencies:
                if not dependency.startswith("plugins.mcp.client."):
                    continue
                entry = dependency.split(".")[3]
                if source not in MCP_CLIENT_CONSUMERS.get(entry, ()):
                    forbidden.add(dependency)
        if source in SDK_FREE and "openai" in {item.partition(".")[0] for item in imports}:
            forbidden.add("openai")
        for destination in sorted(forbidden):
            violations.append({"src": source, "dst": destination, "files": [relative.as_posix()]})
        for dependency in dependencies:
            destination = layer(dependency)
            if destination == BUNDLED_SKILL_ASSETS or (destination in packages and destination != source_layer):
                adjacency[source_layer].add(destination)
                edge_files[(source_layer, destination)].add(relative.as_posix())
    for source in sorted(rules):
        violations.append({"src": source, "dst": "missing guarded module", "files": []})
    return adjacency, edge_files, violations


def tarjan(adjacency: dict[str, set[str]], nodes: set[str]) -> list[list[str]]:
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    output: list[list[str]] = []
    counter = 0

    def visit(node: str) -> None:
        nonlocal counter
        index[node] = low[node] = counter
        counter += 1
        stack.append(node)
        on_stack.add(node)
        for destination in adjacency.get(node, ()):
            if destination not in index:
                visit(destination)
                low[node] = min(low[node], low[destination])
            elif destination in on_stack:
                low[node] = min(low[node], index[destination])
        if low[node] == index[node]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == node:
                    break
            output.append(component)

    sys.setrecursionlimit(10_000)
    for node in sorted(nodes):
        if node not in index:
            visit(node)
    return output


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    packages = discover_packages()
    unknown_packages = sorted(packages - set(ALLOWED_DEPENDENCIES))
    missing_packages = sorted(set(ALLOWED_DEPENDENCIES) - packages)
    layout_errors = plugin_layout_errors(Path(PKG_ROOT))
    adjacency, edge_files, module_errors = build_graph(Path(PKG_ROOT), packages)
    cycles = [sorted(component) for component in tarjan(adjacency, packages) if len(component) > 1]
    forbidden_edges = [
        {"src": source, "dst": destination, "files": sorted(files)}
        for (source, destination), files in sorted(edge_files.items())
        if destination not in ALLOWED_DEPENDENCIES.get(source, frozenset())
    ]
    forbidden_edges.extend(module_errors)
    report = {
        "plugin_layout_errors": layout_errors,
        "unknown_packages": unknown_packages,
        "missing_packages": missing_packages,
        "cycles": cycles,
        "forbidden_edges": forbidden_edges,
    }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"plugin_layout_errors={layout_errors or 'none'}")
        print(f"packages={len(packages)} edges={sum(len(value) for value in adjacency.values())}")
        print(f"unknown_packages={unknown_packages or 'none'}")
        print(f"missing_packages={missing_packages or 'none'}")
        print(f"cycles={cycles or 'none'}")
        print(f"forbidden_edges={len(forbidden_edges)}")
        for edge in forbidden_edges:
            print(f"  {edge['src']} -> {edge['dst']}")
            for filename in edge["files"]:
                print(f"    {filename}")
    violations = len(layout_errors) + len(unknown_packages) + len(missing_packages) + len(cycles) + len(forbidden_edges)
    if violations:
        print(f"FAIL: {violations} architecture violation(s)")
        return 1
    print("OK: explicit package DAG satisfied")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
