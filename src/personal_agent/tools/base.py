from __future__ import annotations

from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS

from dataclasses import asdict
from copy import deepcopy
import json
from typing import Any
from urllib.parse import urlparse

from langchain_core.tools import BaseTool
from langchain_core.runnables import RunnableConfig
from pydantic_core import to_jsonable_python
from jsonschema.validators import validator_for
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext
from personal_agent.kernel.contracts.tool_result import JSON_TOOL_RESULT, ToolResultContract
from personal_agent.kernel.llm_schemas import model_tool_strict, model_tool_wire_name


# Tool governance/result contracts now live in the kernel so the infra and
# governance layers can share them without importing the tools package. They are
# re-exported here to keep ``personal_agent.tools.base`` the import site for the
# behavioral helpers that operate on a LangChain ``BaseTool``.
from personal_agent.kernel.contracts.tool import (
    ConversationToolGroup,
    RiskLevel,
    SideEffectType,
    ToolArtifact,
    ToolBindingIdentity,
    ToolBusinessEffect,
    ToolConcurrency,
    ToolDefinition,
    ToolError,
    ToolErrorKind,
    ToolExposure,
    ToolGovernance,
    ToolInvocationEvent,
)


def require_gateway_context(config: RunnableConfig, *, prompts: PromptCatalog = DEFAULT_PROMPTS) -> ToolGatewayContext:
    context = config.get("configurable", {}).get("__personal_agent_gateway_context")
    if not isinstance(context, ToolGatewayContext):
        raise PermissionError(prompts.render('tools.context_missing'))
    return context


def host_allowed(host: str, allowed_domains: tuple[str, ...]) -> bool:
    """Return whether host matches an exact or subdomain allow-list entry."""
    normalized_host = host.lower().strip(".")
    for allowed in allowed_domains:
        suffix = allowed.lower().strip().lstrip(".")
        if suffix and (
            normalized_host == suffix or normalized_host.endswith("." + suffix)
        ):
            return True
    return False


def url_allowed(url: str, allowed_domains: tuple[str, ...]) -> bool:
    """Return whether a URL is allowed by the domain allow-list.

    An empty allow-list means unrestricted access for the caller.
    """
    if not allowed_domains:
        return True
    host = (urlparse(url).hostname or "").lower()
    return bool(host and host_allowed(host, allowed_domains))


def governance_extras(
    *,
    business_effect: ToolBusinessEffect,
    concurrency: ToolConcurrency,
    retry_safe: bool,
    group: ConversationToolGroup = "extensions",
    exposure: ToolExposure = "public_agent",
    risk_level: RiskLevel = "low",
    requires_confirmation: bool = False,
    side_effects: tuple[SideEffectType, ...] = ("none",),
    permission_scope: str = "agent:tool",
    rollback_supported: bool = False,
    audit_required: bool = True,
    timeout_seconds: float | None = 30.0,
    max_retries: int = 0,
    retry_backoff_seconds: float = 0.2,
    rate_limit_per_minute: int | None = None,
    allowed_domains: tuple[str, ...] = (),
    emits_verified_artifact: bool = False,
) -> dict[str, Any]:
    governance = ToolGovernance(
        business_effect=business_effect,
        concurrency=concurrency,
        retry_safe=retry_safe,
        exposure=exposure,
        risk_level=risk_level,
        requires_confirmation=requires_confirmation,
        side_effects=side_effects,
        permission_scope=permission_scope,
        rollback_supported=rollback_supported,
        audit_required=audit_required,
        timeout_seconds=timeout_seconds,
        max_retries=max_retries,
        retry_backoff_seconds=retry_backoff_seconds,
        rate_limit_per_minute=rate_limit_per_minute,
        allowed_domains=allowed_domains,
        emits_verified_artifact=emits_verified_artifact,
    )
    return {"governance": governance, "group": group}


def tool_success(data: object = None, evidence: list | None = None) -> ToolArtifact:
    return ToolArtifact(ok=True, data=to_jsonable_python(data), error=None, evidence=evidence or [])


def tool_failure(
    error: str, *, error_kind: ToolErrorKind = "unrecoverable"
) -> ToolArtifact:
    return ToolArtifact(
        ok=False, data=None, error=error, error_kind=error_kind, evidence=[]
    )


def _artifact_from(outcome: ToolArtifact | dict[str, Any]) -> ToolArtifact:
    if isinstance(outcome, ToolArtifact):
        return outcome
    return ToolArtifact.model_validate(outcome)


def tool_response(outcome: ToolArtifact | dict[str, Any], *, prompts: PromptCatalog = DEFAULT_PROMPTS) -> tuple[str, ToolArtifact]:
    artifact = _artifact_from(outcome)
    content = (
        json.dumps(artifact.data, ensure_ascii=False, default=str)
        if artifact.ok
        else str(artifact.error or prompts.render('tools.execution_failed'))
    )
    return content, artifact


def tool_schema(tool: BaseTool) -> dict[str, Any]:
    if tool.args_schema is None:
        return {}
    if isinstance(tool.args_schema, dict):
        return tool.args_schema
    return tool.args_schema.model_json_schema()


def tool_governance(tool: BaseTool) -> ToolGovernance:
    governance = (tool.extras or {}).get("governance")
    if not isinstance(governance, ToolGovernance):
        raise ValueError(
            f"Tool {tool.name!r} is missing structured governance metadata."
        )
    return governance


def tool_definition(
    tool: BaseTool, *, prompts: PromptCatalog = DEFAULT_PROMPTS,
    group: ConversationToolGroup | None = None,
) -> ToolDefinition[dict[str, Any], Any]:
    """Adapt a LangChain implementation at its assembly boundary."""
    extras = tool.extras or {}
    name = tool.name
    description = tool.description or name
    schema = deepcopy(tool_schema(tool))
    governance = tool_governance(tool)
    declared_group = group if group is not None else extras.get("group", "extensions")
    strict = model_tool_strict(tool)
    integer_fields = tuple(extras.get("model_integer_string_fields", ()))
    result_contract = extras.get("result_contract", JSON_TOOL_RESULT)
    if not isinstance(result_contract, ToolResultContract):
        raise ValueError(f"Tool {name!r} is missing a typed result contract.")
    identity = extras.get("binding_identity")
    if identity is None:
        identity = ToolBindingIdentity(
            operation_id=name, branch_id="default",
            definition_digest=canonical_digest({
                "version": 1, "name": name, "description": description,
                "arguments": schema, "governance": asdict(governance),
                "strict": strict, "integer_fields": integer_fields, "group": declared_group,
                "result_contract": result_contract.definition_ref,
            }),
        )
    elif not isinstance(identity, ToolBindingIdentity):
        raise ValueError(f"Tool {name!r} is missing a typed binding identity.")
    wire_name = model_tool_wire_name(name)
    aliases = tuple(extras.get("aliases", ()))
    if wire_name != name:
        aliases = (*aliases, wire_name)

    arg_model = tool.args_schema
    json_validator = validator_for(schema)(schema) if isinstance(arg_model, dict) else None

    def validate(arguments: dict[str, Any]) -> dict[str, Any]:
        if json_validator is not None:
            json_validator.validate(arguments)
        elif isinstance(arg_model, type):
            arg_model.model_validate(arguments, context=prompts)
        return arguments

    def execute(arguments: dict[str, Any], context: ToolGatewayContext) -> ToolArtifact:
        message = tool.invoke(
            {"name": name, "args": arguments, "id": context.tool_call_id, "type": "tool_call"},
            config={"configurable": {"__personal_agent_gateway_context": context}},
        )
        artifact = getattr(message, "artifact", None)
        if isinstance(artifact, ToolArtifact):
            return artifact
        if isinstance(artifact, dict) and "ok" in artifact:
            return ToolArtifact.model_validate(artifact)
        return tool_failure(str(getattr(message, "content", prompts.render("tools.execution_failed"))))

    mcp = extras.get("mcp")
    return ToolDefinition(
        name=name, description=description, input_schema=schema, governance=governance,
        binding=identity, validate_arguments=validate, execute=execute, group=declared_group,
        strict=strict, model_integer_string_fields=integer_fields, result_contract=result_contract,
        aliases=aliases, tool_loading=extras.get("mcp_tool_loading"),
        conversation_only=extras.get("conversation_only", False),
        resource_locator_arg=getattr(mcp, "resource_locator_arg", None),
    )


def tool_invocation_event(
    definition: ToolDefinition,
    *,
    tool_call_id: str,
    input: dict[str, Any],
    output: dict[str, Any],
    execution_mode: str,
    step_id: str | None = None,
    session_id: str | None = None,
    turn_id: str | None = None,
    run_id: str | None = None,
    user_id: str | None = None,
    latency_ms: float | None = None,
    langsmith_run_id: str | None = None,
    attempts: int = 1,
    timed_out: bool = False,
    rate_limited: bool = False,
) -> ToolInvocationEvent:
    governance = definition.governance
    artifact = _artifact_from(output)
    return ToolInvocationEvent(
        session_id=session_id,
        turn_id=turn_id,
        run_id=run_id,
        user_id=user_id,
        tool_name=definition.name,
        binding=definition.binding,
        tool_call_id=tool_call_id,
        step_id=step_id,
        execution_mode=execution_mode,
        input=input,
        output=artifact,
        artifact_ok=artifact.ok,
        error=artifact.error,
        error_kind=artifact.error_kind,
        evidence=artifact.evidence,
        latency_ms=latency_ms,
        langsmith_run_id=langsmith_run_id,
        attempts=attempts,
        timed_out=timed_out,
        rate_limited=rate_limited,
        risk_level=governance.risk_level,
        exposure=governance.exposure,
        requires_confirmation=governance.requires_confirmation,
        side_effects=list(governance.side_effects),
        business_effect=governance.business_effect,
        concurrency=governance.concurrency,
        retry_safe=governance.retry_safe,
        permission_scope=governance.permission_scope,
        rollback_supported=governance.rollback_supported,
        audit_required=governance.audit_required,
        timeout_seconds=governance.timeout_seconds,
        max_retries=governance.max_retries,
        rate_limit_per_minute=governance.rate_limit_per_minute,
    )


__all__ = [
    "RiskLevel",
    "SideEffectType",
    "ToolExposure",
    "ToolErrorKind",
    "ToolError",
    "ToolGovernance",
    "ToolArtifact",
    "ToolInvocationEvent",
    "host_allowed",
    "url_allowed",
    "governance_extras",
    "tool_success",
    "tool_failure",
    "tool_response",
    "tool_schema",
    "tool_governance",
    "tool_definition",
    "tool_invocation_event",
]
