from __future__ import annotations

from copy import deepcopy
from typing import Any

from personal_agent.capabilities.contracts.interaction import (
    InteractionToolCallValidation,
    InteractionToolDefinition,
)
from personal_agent.governance.gateway import ToolGateway
from personal_agent.governance.tool_registry import RegisteredTool, ToolRegistry
from personal_agent.kernel.contracts.policy import EntryPolicyDenied
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope
from personal_agent.kernel.contracts.tool import (
    ToolBindingIdentity,
    ToolDefinition,
    ToolErrorKind,
    ToolExposure,
)
from personal_agent.kernel.contracts.tool_origin import (
    ModelToolOrigin,
    RuntimeToolOrigin,
)
from personal_agent.kernel.contracts.tool_result import (
    JSON_TOOL_RESULT,
    ToolResultContract,
)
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

    def get_definition(self, name: str) -> ToolDefinition | None:
        return self._registry.get_definition(name)

    def list_definitions(
        self, *, exposures: set[ToolExposure] | None = None,
    ) -> tuple[ToolDefinition, ...]:
        return tuple(
            entry.definition for entry in self._registry.entries()
            if exposures is None or entry.definition.governance.exposure in exposures
        )

    def inventory_snapshot(self) -> tuple[RegisteredTool, ...]:
        return self._registry.entries()

    def _interaction_tool(
        self, name: str, *, expected_binding: ToolBindingIdentity | None = None,
    ) -> ToolDefinition | None:
        definition = self.get_definition(name)
        if definition is None or definition.governance.exposure != "public_agent":
            return None
        if expected_binding is not None and not definition.binding.accepts_recorded(expected_binding):
            return None
        return definition

    def _workflow_tool(self, name: str) -> ToolDefinition | None:
        definition = self.get_definition(name)
        if definition is None or definition.governance.exposure != "workflow_activity":
            return None
        return definition

    def list_interaction_tools(
        self, *, principal: AuthenticatedPrincipal, source_platform: str,
    ) -> tuple[InteractionToolDefinition, ...]:
        definitions: list[InteractionToolDefinition] = []
        for definition in self.list_definitions(exposures={"public_agent"}):
            governance = definition.governance
            decision = self._gateway.policy_decision(
                definition, principal=principal, source_platform=source_platform,
            )
            if decision.effect in {"deny", "require_escalation"}:
                continue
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

    def interaction_result_contract(
        self, name: str, *, expected_binding: ToolBindingIdentity | None = None,
    ) -> ToolResultContract[Any]:
        definition = self._interaction_tool(name, expected_binding=expected_binding)
        return definition.result_contract if definition is not None else JSON_TOOL_RESULT

    def validate_interaction_call(
        self, name: str, arguments: dict[str, object], *,
        execution_scope: ExecutionScope, origin: ModelToolOrigin, source_platform: str,
        expected_binding: ToolBindingIdentity | None = None,
    ) -> InteractionToolCallValidation:
        if execution_scope.task_id is None:
            raise ValueError("interaction admission requires a tool call identity")
        definition = self._interaction_tool(name, expected_binding=expected_binding)
        if definition is None:
            return InteractionToolCallValidation(
                status="capability_missing",
                message=f"工具 {name!r} 的本步绑定当前不可用。",
            )
        preflight = self._gateway.interaction_preflight(definition, arguments, ToolGatewayContext(
            execution_scope=execution_scope, execution_mode="direct", tool_call_id=execution_scope.task_id,
            origin=origin, source_platform=source_platform,
        ))
        if preflight.status == "permission_denied":
            return preflight
        schema = self._validate_arguments(definition, arguments)
        if schema.status != "accepted":
            return schema
        if preflight.status == "require_confirmation":
            visible = definition.approval_visible_arguments
            if (source_platform != "web" or definition.binding.server_id is None
                    or definition.binding.remote_name is None or visible is None
                    or not set(arguments).issubset(visible) or not _browser_json_preserves_numbers(arguments)):
                return InteractionToolCallValidation(status="permission_denied",
                    message="当前通道或工具未声明可安全、完整展示本次参数的审批入口。")
        return preflight

    def validate_workflow_call(
        self, name: str, arguments: dict[str, object],
    ) -> InteractionToolCallValidation:
        definition = self._workflow_tool(name)
        if definition is None:
            return InteractionToolCallValidation(
                status="capability_missing",
                message=f"Workflow tool {name!r} is not currently available.",
            )
        return self._validate_arguments(definition, arguments)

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
        definition = self.get_definition(name)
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
        self, name: str, arguments: dict[str, Any], *,
        execution_scope: ExecutionScope, tool_call_id: str, source_platform: str,
        origin: ModelToolOrigin,
        allowed_resource_refs: tuple[ResourceRef, ...] = (),
        accepted_request_digest: str | None = None,
        approval: ApprovedToolDispatch | None = None,
        expected_binding: ToolBindingIdentity | None = None,
    ) -> dict[str, Any]:
        definition = self._interaction_tool(name, expected_binding=expected_binding)
        if definition is None:
            return self._missing_tool(name, error_kind="not_executed")
        return self._gateway.invoke(
            definition, arguments,
            ToolGatewayContext(
                execution_scope=execution_scope, execution_mode="direct",
                tool_call_id=tool_call_id, origin=origin, source_platform=source_platform,
                allowed_resource_refs=allowed_resource_refs, accepted_request_digest=accepted_request_digest,
            ), approval=approval,
        )

    def invoke_workflow(
        self, name: str, arguments: dict[str, Any], *,
        execution_scope: ExecutionScope, tool_call_id: str, source_platform: str,
    ) -> dict[str, Any]:
        definition = self._workflow_tool(name)
        if definition is None:
            return tool_failure(
                self._prompts.render("tool_gateway.workflow_not_found", tool_name=name),
                error_kind="invalid_param",
            ).model_dump(mode="json")
        return self._gateway.invoke(
            definition, arguments,
            ToolGatewayContext(
                execution_scope=execution_scope, execution_mode="direct",
                tool_call_id=tool_call_id, origin=RuntimeToolOrigin(), source_platform=source_platform,
            ),
        )

    def _missing_tool(self, name: str, *, error_kind: ToolErrorKind = "unrecoverable") -> dict[str, Any]:
        return tool_failure(
            self._prompts.render("tool_gateway.not_found", tool_name=name), error_kind=error_kind,
        ).model_dump(mode="json")

    def __len__(self) -> int:
        return len(self._registry.entries())

    def __contains__(self, name: str) -> bool:
        return self.get_definition(name) is not None
