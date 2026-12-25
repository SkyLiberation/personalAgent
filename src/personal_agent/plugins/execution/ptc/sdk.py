"""Render the same bound operations used by the dispatcher as a TypeScript SDK."""

import json
from collections.abc import Mapping
from typing import Any

from personal_agent.kernel.contracts.tool import ToolDefinition
from personal_agent.plugins.core.tools.step import ToolStep


def _comment(value: str) -> str:
    text = " ".join(value.split()).replace("*/", "* /")
    return f"/** {text} */ " if text else ""


def _literal(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def typescript(schema: dict[str, Any]) -> str:
    """Describe JSON values. The execution port owns validation, including constraints."""
    def render(node: object, path: tuple[str, ...] = ()) -> str:
        if not isinstance(node, dict):
            return "never" if node is False else "JsonValue"
        if "$ref" in node:
            ref = node["$ref"]
            if ref in path or not ref.startswith("#/"):
                return "JsonValue"
            target = schema
            for part in ref[2:].split("/"):
                target = target.get(part.replace("~1", "/").replace("~0", "~"), {})
            return render(target, (*path, ref))
        if "const" in node:
            return _literal(node["const"])
        if "enum" in node:
            return " | ".join(map(_literal, node["enum"])) or "never"
        for op in ("anyOf", "oneOf", "allOf"):
            if alternatives := node.get(op):
                join = " & " if op == "allOf" else " | "
                return join.join(f"({render(item, path)})" for item in alternatives)
        kind = node.get("type")
        if isinstance(kind, list):
            return " | ".join(render({**node, "type": item}, path) for item in kind)
        if kind == "array":
            return f"Array<{render(node.get('items'), path)}>"
        if kind == "object" or "properties" in node:
            required = node.get("required", ())
            members = []
            for key, spec in node.get("properties", {}).items():
                doc = _comment(spec.get("description", "")) if isinstance(spec, dict) else ""
                optional = "" if key in required else "?"
                members.append(f"{doc}{_literal(key)}{optional}: {render(spec, path)};")
            if not members:
                extra = render(node.get("additionalProperties"), path)
                return f"Record<string, {extra}>"
            return "{ " + " ".join(members) + " }"
        return {"integer": "number", "number": "number", "boolean": "boolean",
                "null": "null", "string": "string"}.get(kind, "JsonValue")

    return render(schema)


def render_sdk(step: ToolStep, tools: Mapping[str, ToolDefinition]) -> str:
    inputs, outputs = [], []
    types: dict[str, str] = {}
    for action in step.definitions:
        name = _literal(action.name)
        note = 'Standalone. Returns to the host.' if step.returns_to_host(action) else ""
        inputs.append(f"  {_comment(note + ' ' + action.description)}{name}: {typescript(action.input_schema)};")
        results = []
        for branch in action.tool_branches:
            tool = tools.get(branch.target_name)
            if tool is None:
                results.append("JsonValue")
                continue
            contract = tool.result_contract
            if contract.definition_ref not in types:
                types[contract.definition_ref] = typescript(contract.output_schema())
            results.append(types[contract.definition_ref])
        output = " | ".join(dict.fromkeys(results)) or "void"
        outputs.append(f"  {name}: {output};")
    return "\n".join((
        "type JsonValue = null | boolean | number | string | JsonValue[] | { [key: string]: JsonValue };",
        "declare function inspect(...values: unknown[]): void;",
        "interface ToolArgsMap {", *inputs, "}",
        "interface ToolOutputMap {", *outputs, "}",
        "type ToolName = keyof ToolArgsMap;",
        "declare const tools: { [K in ToolName]: (args: ToolArgsMap[K]) => Promise<ToolOutputMap[K]> };",
    ))
