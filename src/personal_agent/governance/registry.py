from __future__ import annotations

from copy import deepcopy
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from langchain_core.tools import BaseTool

from personal_agent.capabilities.events import CapabilityEvents
from personal_agent.governance.tool_pipeline import ToolPolicies
from personal_agent.capabilities.contracts.interaction import (
    InteractionToolCallValidation,
    InteractionToolDefinition,
)
from personal_agent.governance.gateway import ToolGateway
from personal_agent.kernel.contracts.policy import EntryPolicyDenied, PolicyEvaluator
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope
from personal_agent.kernel.contracts.tool import (
    ConversationToolGroup,
    ToolBindingIdentity,
    ToolDefinition,
    ToolErrorKind,
    ToolExposure,
)
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin, RuntimeToolOrigin
from personal_agent.kernel.contracts.tool_result import JSON_TOOL_RESULT, ToolResultContract
from personal_agent.kernel.contracts.tool_runtime import ApprovedToolDispatch, ToolAuditSink, ToolGatewayContext
from personal_agent.kernel.observability import PolicyDecisionRecorder
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS
from personal_agent.tools.base import tool_definition, tool_failure


class ToolDefinitionSource(Protocol):
    @property
    def reserved_names(self) -> frozenset[str]: ...

    @property
    def reserved_operations(self) -> frozenset[str]: ...

    def list_tools(self) -> tuple[BaseTool, ...]: ...


def _browser_json_preserves_numbers(value: object) -> bool:
    if isinstance(value, dict):
        return all(_browser_json_preserves_numbers(item) for item in value.values())
    if isinstance(value, (tuple, list)):
        return all(_browser_json_preserves_numbers(item) for item in value)
    return not isinstance(value, int) or abs(value) <= (1 << 53) - 1


@dataclass(frozen=True, slots=True)
class _RegisteredTool:
    definition: ToolDefinition
    adapter: BaseTool | None = None

    @property
    def names(self) -> frozenset[str]:
        return frozenset((self.definition.name, self.definition.binding.operation_id, *self.definition.aliases))


@dataclass(frozen=True, slots=True)
class ToolInventorySnapshot:
    definitions: tuple[ToolDefinition, ...]
    adapters: tuple[BaseTool, ...]


class ToolExecutor:
    """Own static tool registration and resolve live tools from their catalog owners."""

    def __init__(
        self,
        audit_sink: ToolAuditSink | None = None,
        *,
        policy_engine: PolicyEvaluator | None = None,
        policy_decisions: PolicyDecisionRecorder | None = None,
        capability_events: CapabilityEvents | None = None,
        policies: ToolPolicies = ToolPolicies(),
        prompts: PromptCatalog = DEFAULT_PROMPTS,
        authorize_dispatch: Callable[[ToolDefinition, dict[str, Any], ToolGatewayContext], bool] | None = None,
    ) -> None:
        self._prompts = prompts
        self._gateway = ToolGateway(
            capability_events=capability_events, policies=policies,
            prompts=prompts, audit_sink=audit_sink, policy_engine=policy_engine,
            policy_decisions=policy_decisions,
            authorize_dispatch=authorize_dispatch,
        )
        self._registered: dict[str, _RegisteredTool] = {}
        self._sources: list[ToolDefinitionSource] = []
        self._sealed = False

    def seal(self, local_names: frozenset[str]) -> None:
        """Stop accepting mounts. Registered sources still own their live catalog."""
        self.require_building()
        self._check_name_collisions(local_names, self._reserved_names())
        self._sealed = True

    def require_building(self) -> None:
        if self._sealed:
            raise RuntimeError("工具装配已结束")

    def close(self) -> None:
        self._gateway.close()

    def register(self, tool: BaseTool | ToolDefinition, *, group: ConversationToolGroup | None = None) -> None:
        self.require_building()
        entry = self._entry(tool, group=group)
        if len(set(entry.definition.aliases)) != len(entry.definition.aliases):
            raise ValueError(f"{entry.definition.name!r} has duplicate aliases")
        for alias in entry.definition.aliases:
            if alias == entry.definition.name or alias == entry.definition.binding.operation_id:
                raise ValueError(f"{entry.definition.name!r} uses its own name as an alias")
        self._check_name_collisions(entry.names, self._reserved_names())
        self._registered[entry.definition.name] = entry

    def register_source(self, source: ToolDefinitionSource) -> None:
        self.require_building()
        self._check_name_collisions(source.reserved_names | source.reserved_operations, self._reserved_names())
        self._source_entries(source)
        self._sources.append(source)

    def _entry(self, tool: BaseTool | ToolDefinition, *, group: ConversationToolGroup | None = None) -> _RegisteredTool:
        if isinstance(tool, ToolDefinition):
            return _RegisteredTool(tool)
        definition = tool_definition(tool, prompts=self._prompts, group=group)
        return _RegisteredTool(definition, adapter=tool)

    def _reserved_names(self) -> frozenset[str]:
        return frozenset(
            name for entry in self._registered.values() for name in entry.names
        ).union(*(source.reserved_names | source.reserved_operations for source in self._sources))

    @staticmethod
    def _check_name_collisions(names: frozenset[str], occupied: frozenset[str]) -> None:
        collisions = names & occupied
        if collisions:
            labels = ", ".join(sorted(collisions))
            raise ValueError(f"Tool binding names or identifiers already registered: {labels}")

    def _source_entries(self, source: ToolDefinitionSource) -> tuple[_RegisteredTool, ...]:
        entries = tuple(self._entry(tool) for tool in source.list_tools())
        reserved_names = source.reserved_names
        reserved_ids = reserved_names | source.reserved_operations
        names: set[str] = set()
        for entry in entries:
            definition = entry.definition
            if not {definition.name, *definition.aliases} <= reserved_names:
                raise ValueError(f"Tool {definition.name!r} publishes an unreserved name or alias")
            if definition.binding.operation_id not in reserved_ids:
                raise ValueError(f"Tool {definition.name!r} publishes an unreserved operation identifier")
            self._check_name_collisions(entry.names, names)
            names.update(entry.names)
        return entries

    def _entries(self) -> tuple[_RegisteredTool, ...]:
        return (*self._registered.values(), *(
            entry for source in self._sources for entry in self._source_entries(source)
        ))

    def _resolve(self, name: str) -> _RegisteredTool | None:
        direct = self._registered.get(name)
        if direct is not None:
            return direct
        for entry in self._registered.values():
            if name in entry.names:
                return entry
        for source in self._sources:
            if name in source.reserved_names or name in source.reserved_operations:
                return next((entry for entry in self._source_entries(source) if name in entry.names), None)
        return None

    def get_definition(self, name: str) -> ToolDefinition | None:
        entry = self._resolve(name)
        return entry.definition if entry else None

    def list_definitions(
        self, *, exposures: set[ToolExposure] | None = None,
    ) -> tuple[ToolDefinition, ...]:
        return tuple(
            entry.definition for entry in self._entries()
            if exposures is None or entry.definition.governance.exposure in exposures
        )

    def inventory_snapshot(self) -> ToolInventorySnapshot:
        entries = self._entries()
        return ToolInventorySnapshot(
            definitions=tuple(entry.definition for entry in entries),
            adapters=tuple(entry.adapter for entry in entries if entry.adapter is not None),
        )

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
        return len(self._entries())

    def __contains__(self, name: str) -> bool:
        return self._resolve(name) is not None
