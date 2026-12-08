"""Compile discovered MCP contracts and bind one operation to its catalog revision."""

from __future__ import annotations

import base64
import binascii
from ipaddress import ip_address
import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError
from jsonschema.protocols import Validator
from jsonschema.validators import validator_for
from langchain_core.tools import BaseTool, StructuredTool
from referencing import Registry, Resource, exceptions as reference_errors
from referencing.jsonschema import DRAFT202012

from personal_agent.capabilities.contracts.execution import MCPCapability
from personal_agent.infra.mcp import MCPError, MCPToolDefinition, MCPToolReportedError
from personal_agent.kernel.config_models import MCPServerConfig, MCPToolConfig
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.tool import SideEffectType, ToolBindingIdentity
from personal_agent.kernel.mcp_names import mcp_tool_name
from personal_agent.tools.base import ToolError, governance_extras, tool_response, tool_success
from personal_agent.tools.mcp_results import MCP_RESULT_CONTRACT


@dataclass(frozen=True, slots=True)
class MCPToolMetadata:
    business_role: str | None
    binding_group_ref: str | None
    resource_locator_arg: str | None


MCPInvoke = Callable[[ToolBindingIdentity, dict[str, Any]], dict[str, Any]]


def mcp_tool_metadata(tool: BaseTool) -> MCPToolMetadata | None:
    metadata = (tool.extras or {}).get("mcp")
    return metadata if isinstance(metadata, MCPToolMetadata) else None


def build_mcp_tool(
    server: MCPServerConfig,
    mapping: MCPToolConfig,
    remote: MCPToolDefinition,
    generation: str,
    invoke: MCPInvoke,
    *,
    source_instance: str,
) -> BaseTool:
    tool_name = mcp_tool_name(server.server_id, remote.name)
    input_validator = _schema_validator(remote.input_schema, f"{tool_name} input", object_root=True)
    remote_output = (
        _schema_validator(remote.output_schema, f"{tool_name} remote output", object_root=True)
        if remote.declares_output_schema else None
    )
    local_output = (
        _schema_validator(mapping.output_schema, f"{tool_name} local output")
        if mapping.output_schema is not None else None
    )
    properties = remote.input_schema.get("properties", {})
    side_effects = _declared_side_effects(server, mapping)
    if mapping.resource_locator_arg is not None and mapping.resource_locator_arg not in properties:
        raise MCPError(f"MCP tool {tool_name} declares an unknown resource locator argument.")
    for field in mapping.model_integer_string_fields:
        field_schema = properties.get(field)
        if not isinstance(field_schema, dict) or field_schema.get("type") != "integer":
            raise MCPError(f"MCP tool {tool_name} declares an unsupported integer string argument.")

    identity = ToolBindingIdentity(
        operation_id=f"mcp:{server.server_id}:{remote.name}",
        branch_id=tool_name,
        definition_digest=canonical_digest({
            "server": _transport_identity(server),
            "mapping": mapping.model_dump(mode="json"),
            "description": remote.description,
            "input_schema": remote.input_schema,
            "output_schema": remote.output_schema,
        }),
        server_id=server.server_id,
        remote_name=remote.name,
        generation=generation,
        source_instance=source_instance,
    )

    def execute(**arguments: Any):
        try:
            input_validator.validate(arguments)
            json.dumps(arguments, allow_nan=False)
        except (ValidationError, ValueError, TypeError):
            raise ToolError(f"MCP arguments for {tool_name} do not match its input contract.", kind="invalid_param") from None
        try:
            result = invoke(identity, arguments)
        except MCPToolReportedError as error:
            raise ToolError(str(error), kind="unrecoverable") from None
        except MCPError as error:
            if error.kind == "transient" and mapping.retry_safe:
                kind = "transient"
            elif error.not_sent:
                kind = "not_executed"
            elif mapping.business_effect != "read":
                kind = "unknown"
            else:
                kind = "unrecoverable"
            raise ToolError(str(error), kind=kind) from None
        try:
            data = _validated_output(server.server_id, remote.name, result, remote_output, local_output)
        except MCPError as error:
            kind = "invalid_result" if mapping.business_effect == "read" else "unknown"
            raise ToolError(str(error), kind=kind) from None
        return tool_response(tool_success(data))

    extras = {
        "strict": False,
        **governance_extras(
            business_effect=mapping.business_effect,
            concurrency=mapping.concurrency,
            retry_safe=mapping.retry_safe,
            exposure=mapping.exposure,
            risk_level=mapping.risk_level,
            requires_confirmation=mapping.requires_confirmation,
            side_effects=side_effects,
            permission_scope=mapping.permission_scope,
            rollback_supported=mapping.rollback_supported,
            audit_required=mapping.audit_required,
            timeout_seconds=mapping.timeout_seconds,
            max_retries=mapping.max_retries,
            retry_backoff_seconds=mapping.retry_backoff_seconds,
            rate_limit_per_minute=mapping.rate_limit_per_minute,
            allowed_domains=mapping.allowed_domains,
        ),
        "mcp": MCPToolMetadata(mapping.business_role, mapping.binding_group_ref, mapping.resource_locator_arg),
        "binding_identity": identity,
        "approval_visible_arguments": mapping.approval_visible_arguments,
        "mcp_tool_loading": server.tool_loading,
        "model_integer_string_fields": mapping.model_integer_string_fields,
        "result_contract": MCP_RESULT_CONTRACT,
    }
    if mapping.semantic_domains is not None:
        extras["mcp_capability"] = MCPCapability.from_dimensions(
            capability_id=identity.operation_id,
            provider=server.server_id,
            local_name=tool_name,
            server_id=server.server_id,
            remote_tool_name=remote.name,
            description=remote.description,
            semantic_domains=mapping.semantic_domains,
            resource_types=mapping.resource_types,
            operations=mapping.operations,
            risk_level=mapping.risk_level,
            side_effects=side_effects,
            auth_scope=mapping.permission_scope,
            trust_level=mapping.trust_level,
            credential_mode=mapping.credential_mode,
            data_egress_class=mapping.data_egress_class,
            attestation_status=mapping.attestation_status,
            freshness_profile=mapping.freshness_profile,
            output_contract=mapping.output_contract,
            evidence_contract=mapping.evidence_contract,
            failure_semantics=mapping.failure_semantics,
            provider_priority=mapping.provider_priority,
            input_schema=remote.input_schema,
            output_schema=mapping.output_schema or remote.output_schema,
            examples=mapping.examples,
        )

    return StructuredTool.from_function(
        func=execute, name=tool_name, description=remote.description, args_schema=remote.input_schema,
        infer_schema=False, response_format="content_and_artifact", extras=extras,
    )


def _transport_identity(server: MCPServerConfig) -> dict[str, Any]:
    if server.transport == "http":
        target = urlsplit(server.endpoint or "")
        return {"transport": "http", "authority": target.netloc, "scheme": target.scheme, "path": target.path}
    return {"transport": "stdio", "command": server.command, "args": server.args}


def _declared_side_effects(server: MCPServerConfig, mapping: MCPToolConfig) -> tuple[SideEffectType, ...]:
    effects = mapping.side_effects
    if server.transport == "stdio" or "external_network" in effects:
        return effects
    host = urlsplit(server.endpoint or "").hostname or ""
    if host.rstrip(".") == "localhost":
        return effects
    try:
        if ip_address(host).is_loopback:
            return effects
    except ValueError:
        pass
    return (*tuple(effect for effect in effects if effect != "none"), "external_network")


def _schema_validator(schema: Any, contract: str, *, object_root: bool = False) -> Validator:
    if not isinstance(schema, dict) or object_root and schema.get("type") != "object":
        raise MCPError(f"MCP tool {contract} Schema must declare an object.")
    dialect = validator_for(schema, default=None) if "$schema" in schema else Draft202012Validator
    if dialect is None:
        raise MCPError(f"MCP tool {contract} Schema uses an unsupported dialect.")
    try:
        dialect.check_schema(schema)
        resource = Resource.from_contents(schema, default_specification=DRAFT202012)
        resolver = Registry().resolver_with_root(resource)
        for node in _schema_nodes(schema):
            for key in ("$ref", "$dynamicRef", "$recursiveRef"):
                if key not in node:
                    continue
                reference = node[key]
                if not isinstance(reference, str) or not reference.startswith("#") or key != "$ref":
                    raise MCPError(f"MCP tool {contract} Schema uses an unsupported reference.")
                resolver.lookup(reference)
    except (SchemaError, reference_errors.Unresolvable, RecursionError):
        raise MCPError(f"MCP tool {contract} Schema is invalid.") from None
    return dialect(schema, registry=Registry())


_SCHEMA_MAPS = ("$defs", "definitions", "properties", "patternProperties", "dependentSchemas", "dependencies")
_SCHEMA_CHILDREN = (
    "additionalItems", "additionalProperties", "allOf", "anyOf", "contains", "else", "if", "items",
    "not", "oneOf", "prefixItems", "propertyNames", "then", "unevaluatedItems", "unevaluatedProperties",
)


def _schema_nodes(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for keyword in _SCHEMA_MAPS:
            children = value.get(keyword)
            if isinstance(children, dict):
                for child in children.values():
                    yield from _schema_nodes(child)
        for keyword in _SCHEMA_CHILDREN:
            yield from _schema_nodes(value.get(keyword))
    elif isinstance(value, list):
        for child in value:
            yield from _schema_nodes(child)


def _validated_output(
    server_id: str,
    remote_name: str,
    result: dict[str, Any],
    remote_validator: Validator | None,
    local_validator: Validator | None,
) -> dict[str, Any]:
    content = result.get("content")
    if not isinstance(content, list) or not all(_valid_content_block(block) for block in content):
        raise MCPError("MCP tool returned invalid content blocks.")
    structured = result.get("structuredContent")
    if structured is not None and not isinstance(structured, dict):
        raise MCPError("MCP tool returned non-object structuredContent.")
    for validator in (remote_validator, local_validator):
        if validator is not None:
            if not isinstance(structured, dict):
                raise MCPError("MCP tool did not return its required structuredContent.")
            try:
                validator.validate(structured)
            except ValidationError:
                raise MCPError("MCP tool result violates its declared output Schema.") from None
    if local_validator is not None and len(content) == 1 and content[0]["type"] == "text":
        try:
            serialized = json.loads(content[0]["text"])
        except ValueError:
            serialized = None
        if isinstance(serialized, (dict, list)) and serialized != structured:
            raise MCPError("MCP tool structuredContent conflicts with its JSON text content.")
    return {
        "provider": "mcp",
        "server_id": server_id,
        "remote_name": remote_name,
        "text": "\n".join(block["text"] for block in content if block["type"] == "text") or None,
        "structured_content": structured,
        "content": content,
        "raw": result,
    }


def _valid_content_block(block: Any) -> bool:
    if not isinstance(block, dict):
        return False
    kind = block.get("type")
    if not isinstance(kind, str):
        return False
    if kind == "text":
        return isinstance(block.get("text"), str)
    if kind in {"image", "audio"}:
        return isinstance(block.get("mimeType"), str) and _valid_base64(block.get("data"))
    if kind == "resource_link":
        return _has_resource_uri(block) and isinstance(block.get("name"), str)
    if kind == "resource":
        resource = block.get("resource")
        if not isinstance(resource, dict) or not _has_resource_uri(resource):
            return False
        if "text" in resource:
            return isinstance(resource["text"], str) and "blob" not in resource
        return _valid_base64(resource.get("blob"))
    return False


def _has_resource_uri(resource: dict[str, Any]) -> bool:
    return isinstance(resource.get("uri"), str) and bool(resource["uri"])


def _valid_base64(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        return False
    return True
