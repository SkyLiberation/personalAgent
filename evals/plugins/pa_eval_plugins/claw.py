"""Task environment bindings for the evaluation Web launcher."""

from functools import partial
from hashlib import sha256
from importlib import import_module
import json
import os

import httpx
from jsonschema import Draft202012Validator
from personal_agent.orchestration.conversation_tools import Plugin, PluginContribution, ToolGroup
from personal_agent.kernel.contracts.tool import (
    ToolArtifact,
    ToolBindingIdentity,
    ToolDefinition,
    ToolError,
    ToolGovernance,
)


def validate(validator, arguments):
    error = next(validator.iter_errors(arguments), None)
    if error:
        raise ToolError(error.message, kind="invalid_param")
    return arguments


def execute(name, arguments, context):
    actor = context.execution_scope.session_id
    if not actor:
        raise ToolError("Missing authenticated caller session", kind="permission")
    result = (
        httpx.post(
            f"http://127.0.0.1:{os.environ['CLAW_PORT']}/call",
            headers={"Authorization": "Bearer " + os.environ["CLAW_TOKEN"]},
            json={"actor": actor, "tool": name, "arguments": arguments},
            timeout=85,
        )
        .raise_for_status()
        .json()
    )
    if not result["ok"]:
        raise ToolError(result["error"])
    return ToolArtifact(ok=True, data=result["value"])


def contribute() -> PluginContribution:
    workspace = import_module("evals.ClawArena-Team.workspace")
    definitions = []
    for name, schema in workspace.schemas().items():
        read = name == "arena_inspect"
        definitions.append(
            ToolDefinition(
                name=name,
                description=schema["description"],
                input_schema=schema["parameters"],
                strict=False,
                governance=ToolGovernance(
                    business_effect="read" if read else "write",
                    concurrency="parallel" if read else "exclusive",
                    retry_safe=read,
                    side_effects=("read_local",) if read else ("write_local",),
                    timeout_seconds=90,
                ),
                binding=ToolBindingIdentity(
                    operation_id=name,
                    branch_id="clawarena",
                    remote_name=name,
                    server_id="clawarena",
                    definition_digest=sha256(
                        json.dumps(schema, sort_keys=True).encode()
                    ).hexdigest(),
                ),
                validate_arguments=partial(
                    validate, Draft202012Validator(schema["parameters"])
                ),
                execute=partial(execute, name),
            )
        )
    return PluginContribution(tools=(ToolGroup(tuple(definitions)),))


plugin = Plugin(contribute)
