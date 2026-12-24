from __future__ import annotations

from copy import deepcopy
from typing import Any

from personal_agent.capabilities.contracts.interaction import (
    InteractionToolCall,
    InteractionToolCallValidation,
    InteractionToolDefinition,
    InteractionToolResult,
)
from personal_agent.governance.gateway import ToolGateway
from personal_agent.governance.tool_registry import ToolRegistry
from personal_agent.kernel.contracts.policy import EntryPolicyDenied
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope
from personal_agent.kernel.contracts.tool import (
    ToolDefinition,
    ToolErrorKind,
    ToolExposure,
)
from personal_agent.kernel.contracts.tool_origin import RuntimeToolOrigin
from personal_agent.kernel.contracts.tool_result import JSON_TOOL_RESULT
from personal_agent.kernel.contracts.tool_runtime import (
    ApprovedToolDispatch,
    ToolGatewayContext,
)
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.tools.base import tool_failure


def _browser_json_preserves_numbers(value: object) -> bool:
    if isinstance(value, dict):
        return all(_browser_json_preserves_numbers(item) for item in value.values())
    if isinstance(value, (tuple, list)):
        return all(_browser_json_preserves_numbers(item) for item in value)
    return not isinstance(value, int) or abs(value) <= (1 << 53) - 1


class ToolExecutor:
    """Resolve operations from the selected root, then enter the governed gateway."""

    def __init__(self, registry: ToolRegistry, gateway: ToolGateway, prompts: PromptCatalog) -> None:
        self._registry = registry
        self._gateway = gateway
        self._prompts = prompts

    def stop_accepting(self) -> None:
        self._gateway.stop_accepting()

    def close(self) -> None:
        self._gateway.close()

    @property
    def registry(self) -> ToolRegistry:
        return self._registry

    def list_definitions(
        self, *, exposures: set[ToolExposure] | None = None,
    ) -> tuple[ToolDefinition, ...]:
        return tuple(
            entry.definition for entry in self._registry.entries()
            if exposures is None or entry.definition.governance.exposure in exposures
        )

    def _interaction_tool(self, call: InteractionToolCall) -> ToolDefinition | None:
        definition = self._registry.get_definition(call.name)
        if (definition is None or definition.governance.exposure != "public_agent"
                or not definition.binding.accepts_recorded(call.binding)):
            return None
        return definition

    def interaction_definitions(
        self, *, principal: AuthenticatedPrincipal, source_platform: str,
    ) -> tuple[ToolDefinition, ...]:
        return tuple(
            definition for definition in self.list_definitions(exposures={"public_agent"})
            if self._gateway.policy_decision(
                definition, principal=principal, source_platform=source_platform,
            ).effect not in {"deny", "require_escalation"}
        )

    def list_interaction_tools(
        self, *, principal: AuthenticatedPrincipal, source_platform: str,
    ) -> tuple[InteractionToolDefinition, ...]:
        definitions: list[InteractionToolDefinition] = []
        for definition in self.interaction_definitions(principal=principal, source_platform=source_platform):
            governance = definition.governance
            definitions.append(InteractionToolDefinition(
                name=definition.name, description=definition.description,
                input_schema=deepcopy(definition.input_schema), strict=definition.strict,
                model_integer_string_fields=definition.model_integer_string_fields,
                read_only=governance.business_effect == "read",
                planning_safe=governance.planning_safe,
                safely_retryable=governance.retry_safe,
                emits_verified_artifact=governance.emits_verified_artifact,
                binding=definition.binding, concurrency=governance.concurrency,
                group=definition.group, tool_loading=definition.tool_loading,
            ))
        return tuple(definitions)

    def validate_interaction_call(self, call: InteractionToolCall) -> InteractionToolCallValidation:
        definition = self._interaction_tool(call)
        if definition is None:
            return InteractionToolCallValidation(
                status="capability_missing",
                message=f"工具 {call.name!r} 的本步绑定当前不可用。",
            )
        preflight = self._gateway.interaction_preflight(definition, call.arguments, ToolGatewayContext(
            execution_scope=call.scope, execution_mode="direct", tool_call_id=call.call_id,
            origin=call.origin, source_platform=call.source_platform,
        ))
        if preflight.status == "permission_denied":
            return preflight
        schema = self._validate_arguments(definition, call.arguments)
        if schema.status != "accepted":
            return schema
        if preflight.status == "require_confirmation":
            visible = definition.approval_visible_arguments
            if (call.source_platform != "web" or definition.binding.server_id is None
                    or definition.binding.remote_name is None or visible is None
                    or not set(call.arguments).issubset(visible) or not _browser_json_preserves_numbers(call.arguments)):
                return InteractionToolCallValidation(status="permission_denied",
                    message="当前通道或工具未声明可安全、完整展示本次参数的审批入口。")
        return preflight

    @staticmethod
    def _validate_arguments(
        definition: ToolDefinition, arguments: dict[str, object],
    ) -> InteractionToolCallValidation:
        try:
            definition.validate_arguments(arguments)
        except Exception as exc:
            return InteractionToolCallValidation(status="invalid_arguments", message=str(exc))
        return InteractionToolCallValidation(status="accepted")

    def invoke_direct(
        self, name: str, arguments: dict[str, Any], *,
        execution_scope: ExecutionScope, source_platform: str | None,
        admin_tool_access: bool = False,
    ) -> dict[str, Any]:
        definition = self._registry.get_definition(name)
        if definition is None or definition.conversation_only:
            return self._missing_tool(name)
        if source_platform == "web":
            if definition.governance.exposure == "admin" and not admin_tool_access:
                raise EntryPolicyDenied("Admin access required.")
            if definition.governance.exposure == "workflow_activity":
                return self._missing_tool(name, error_kind="permission")
        return self._gateway.invoke(
            definition, arguments,
            ToolGatewayContext(
                execution_scope=execution_scope, execution_mode="direct",
                tool_call_id=f"direct-{name}", origin=RuntimeToolOrigin(), source_platform=source_platform,
            ),
        )

    def invoke_interaction(
        self, call: InteractionToolCall, *,
        allowed_resource_refs: tuple[ResourceRef, ...],
        accepted_request_digest: str | None = None,
        approval: ApprovedToolDispatch | None = None,
    ) -> InteractionToolResult:
        definition = self._interaction_tool(call)
        if definition is None:
            return InteractionToolResult(self._missing_tool(call.name, error_kind="not_executed"), JSON_TOOL_RESULT)
        result = self._gateway.invoke(
            definition, call.arguments,
            ToolGatewayContext(
                execution_scope=call.scope, execution_mode="direct",
                tool_call_id=call.call_id, origin=call.origin, source_platform=call.source_platform,
                deadline=call.deadline, allowed_resource_refs=allowed_resource_refs, accepted_request_digest=accepted_request_digest,
            ), approval=approval,
        )
        return InteractionToolResult(result, definition.result_contract)

    def _missing_tool(self, name: str, *, error_kind: ToolErrorKind = "unrecoverable") -> dict[str, Any]:
        return tool_failure(
            self._prompts.render("tool_gateway.not_found", tool_name=name), error_kind=error_kind,
        ).model_dump(mode="json")
