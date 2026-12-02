"""Compose the workspace use case with a dedicated governed Filesystem binding."""

from __future__ import annotations

from collections.abc import Callable

from personal_agent.application.conversation.journal import InMemoryInteractionJournal
from personal_agent.application.conversation.workspace_changes import (
    Outcome, WorkspaceChange, WorkspaceChangeBinding, WorkspaceChangeService,
)
from personal_agent.governance.gateway import ToolAuditSink, ToolGateway
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.policy import PolicyEvaluator
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool import ToolBindingIdentity, ToolDefinition
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext
from personal_agent.kernel.mcp_names import mcp_tool_name
from personal_agent.kernel.observability import PolicyDecisionRecorder
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.mcp_bindings import MCPToolSource
from personal_agent.tools.base import tool_definition


_WORKSPACE_OPERATIONS = ("create_directory", "move_file")


class _WorkspaceToolPort:
    def __init__(
        self, gateway: ToolGateway, source: MCPToolSource,
        bindings: dict[str, ToolBindingIdentity], prompts: PromptCatalog,
    ) -> None:
        self._gateway = gateway
        self._source = source
        self._bindings = bindings
        self._prompts = prompts

    def _resolve(self, kind: str) -> ToolDefinition | None:
        name = mcp_tool_name(self._source.server_id, kind)
        provider_tool = self._source.get_tool(name)
        if provider_tool is None:
            return None
        definition = tool_definition(provider_tool, prompts=self._prompts)
        return definition if self._bindings[kind].has_same_contract(definition.binding) else None

    def permitted(self, kind, scope: ExecutionScope) -> bool:
        definition = self._resolve(kind)
        return definition is not None and self._gateway.policy_decision(
            definition, principal=scope.principal, source_platform="web",
        ).effect in {"allow", "require_confirmation"}

    def binding_for(self, kind: str) -> ToolBindingIdentity:
        return self._bindings[kind].stable_contract()

    def dispatch(self, change: WorkspaceChange, scope: ExecutionScope, *,
                 origin: ModelToolOrigin, tool_call_id: str) -> Outcome:
        definition = self._resolve(change.kind)
        if definition is None:
            return "blocked"
        result = self._gateway.invoke_confirmed(
            definition, change.model_dump(exclude={"kind"}),
            ToolGatewayContext(execution_scope=scope, execution_mode="direct", source_platform="web",
                               tool_call_id=tool_call_id, origin=origin),
        )
        if result["ok"]:
            return "applied"
        return "blocked" if result.get("error_kind") in {"not_executed", "permission", "invalid_param"} else "unknown"


def bind_workspace_changes(
    settings: Settings, mcp_sources: tuple[MCPToolSource, ...], *,
    policy: PolicyEvaluator, decisions: PolicyDecisionRecorder, audit: ToolAuditSink,
    journal: InMemoryInteractionJournal, prompts: PromptCatalog,
) -> tuple[WorkspaceChangeService | None, Callable[[], None] | None]:
    config = settings.workspace_changes
    if config is None:
        return None, None
    server = next((item for item in settings.mcp.servers
                   if item.server_id == config.server_id and item.enabled), None)
    if server is None or server.transport != "stdio":
        raise ValueError("工作区变更要求独立的 stdio 文件系统 Server")
    source = next((item for item in mcp_sources if item.server_id == config.server_id), None)
    if source is None:
        raise ValueError("工作区变更要求已装配的文件系统 Server")
    names = {kind: mcp_tool_name(source.server_id, kind) for kind in _WORKSPACE_OPERATIONS}
    gateway = ToolGateway(
        policy_engine=policy, policy_decisions=decisions, audit_sink=audit, prompts=prompts,
        application_owned_tools=frozenset(names.values()),
    )
    bindings: dict[str, ToolBindingIdentity] = {}
    for kind, name in names.items():
        tool = source.get_tool(name)
        if tool is None:
            raise ValueError(f"工作区映射不存在：{name}")
        definition = tool_definition(tool, prompts=prompts)
        identity = definition.binding
        governance = definition.governance
        if (identity.server_id != source.server_id or identity.remote_name != kind
                or governance.business_effect == "read" or governance.concurrency != "exclusive"
                or governance.retry_safe or not governance.requires_confirmation):
            raise ValueError(f"工作区映射须绑定原文件操作、强制确认且关闭重试：{name}")
        bindings[kind] = identity
    source.exclude(frozenset(names.values()))
    binding = WorkspaceChangeBinding(
        principal=config.principal, session_id=config.conversation_id, root=config.root,
        digest=canonical_digest({
            "workspace": config.model_dump(mode="json"), "provider": server.model_dump(mode="json"),
            "operations": {kind: identity.stable_contract().model_dump(mode="json")
                           for kind, identity in bindings.items()},
        }),
    )
    service = WorkspaceChangeService(binding, _WorkspaceToolPort(gateway, source, bindings, prompts), journal)
    return service, gateway.close
