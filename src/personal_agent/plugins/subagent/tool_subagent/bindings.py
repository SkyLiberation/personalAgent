"""Shared tool binding, activation receipt and visible resource resolution."""

from collections.abc import Callable

from pydantic import BaseModel

from personal_agent.application.artifacts.models import artifact_file_path
from personal_agent.kernel.contracts.agent import SubagentProfile
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.tool import (
    ToolArtifact,
    ToolBindingIdentity,
    ToolDefinition,
    ToolGovernance,
)
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext
from personal_agent.plugins.subagent.subagent.contracts import (
    AcceptedActivation,
)


def deferred_tool_definition(
    name: str,
    args: type[BaseModel],
    description: str,
    invoke: Callable,
    *,
    group: str,
    profiles: tuple[SubagentProfile, ...] = (),
) -> ToolDefinition:
    schema = args.model_json_schema()
    if profiles:
        schema["properties"]["profile"]["enum"] = [p.agent_id for p in profiles]
    targets = tuple(p.binding_ref for p in profiles if p.protocol != "local")
    binding = ToolBindingIdentity(
        operation_id=name,
        branch_id="conversation",
        definition_digest=canonical_digest((name, schema, description, *targets)),
    )
    return ToolDefinition(
        name=name,
        description=description,
        input_schema=schema,
        binding=binding,
        governance=ToolGovernance(
            business_effect="write",
            concurrency="exclusive",
            retry_safe=True,
            permission_scope="conversation:deferred_work",
            side_effects=("write_local",),
        ),
        validate_arguments=args.model_validate,
        execute=invoke,
        group=group,
        conversation_only=True,
        strict=False,
    )


def accepted(value: AcceptedActivation) -> ToolArtifact:
    return ToolArtifact(
        ok=True,
        data={
            "status": "accepted",
            "child_ref": value.child_ref,
            "activation_ref": value.activation_ref.model_dump(mode="json"),
        },
    )


def authorized_inputs(paths: tuple[str, ...], context: ToolGatewayContext) -> tuple[ResourceRef, ...]:
    visible: dict[str, set[ResourceRef]] = {}
    for ref in context.allowed_resource_refs:
        if ref.resource_type == "artifact":
            visible.setdefault(artifact_file_path(ref), set()).add(ref)
    if len(set(paths)) != len(paths) or any(len(visible.get(path, ())) != 1 for path in paths):
        raise PermissionError("input_refs must use distinct, exact file_path values visible to this task")
    return tuple(next(iter(visible[path])) for path in paths)
