"""Compose the workspace use case with a dedicated governed Filesystem binding."""

from __future__ import annotations

import os
import re
import stat
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from pydantic import BaseModel, Field, ValidationError

from personal_agent.application.conversation.contributions import ParentServices
from personal_agent.application.conversation.workspace_changes import (
    WORKSPACE_CHANGES,
    Outcome,
    WorkspaceChange,
    WorkspaceChangeBinding,
    WorkspaceChangeService,
    change_paths,
)
from personal_agent.application.workspace.sandbox import WorkspaceDirectoryBinding
from personal_agent.capabilities.tool_hooks import ToolStages
from personal_agent.governance.gateway import ToolAuditSink, ToolGateway
from personal_agent.governance.tool_policies import ToolLimits
from personal_agent.governance.tool_registry import ToolRegistry
from personal_agent.kernel.config import Settings
from personal_agent.kernel.config_models import MCPServerConfig
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.policy import PolicyEvaluator
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool import ToolBindingIdentity, ToolDefinition
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.contracts.tool_runtime import (
    ApprovedToolDispatch,
    ToolGatewayContext,
)
from personal_agent.kernel.mcp_names import mcp_tool_name
from personal_agent.kernel.observability import PolicyDecisionRecorder
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.plugin_api import PluginContribution
from personal_agent.plugins.sandbox.sandbox_policy.policy import SandboxPolicyService
from personal_agent.infra.workspace.deployment import WorkspaceDeployment
from personal_agent.plugins.core.session_data.journal import SessionData
from personal_agent.plugins.mcp.client.source import MCPToolSource
from personal_agent.tools.base import tool_definition

_WORKSPACE_OPERATIONS = ("create_directory", "move_file")
_FILESYSTEM_READ_OPERATIONS = frozenset({
    "directory_tree", "get_file_info", "list_allowed_directories", "list_directory", "list_directory_with_sizes",
    "read_file", "read_text_file", "read_media_file", "read_multiple_files", "search_files",
})
_DOCKER_DISCOVERY_ENV = frozenset({
    "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
    "HOMEDRIVE", "HOMEPATH", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432",
})


class _DockerMount(BaseModel):
    type: str = Field(alias="Type")
    source: str = Field(default="", alias="Source")
    destination: PurePosixPath = Field(alias="Destination")
    writable: bool = Field(alias="RW")


class _DockerContainer(BaseModel):
    id: str
    mounts: tuple[_DockerMount, ...]


def _same_or_overlapping(source: Path, directory: Path) -> bool:
    if not source.is_absolute():
        raise ValueError("无法证明审批文件容器的宿主挂载来源")
    source = source.resolve(strict=True)
    return any(directory.samefile(parent) for parent in (source, *source.parents)) or any(
        source.samefile(parent) for parent in directory.parents
    )


def _verify_container_binding(server: MCPServerConfig, directory: WorkspaceDirectoryBinding,
                              other_servers: tuple[MCPServerConfig, ...]) -> None:
    command = server.command or ""
    args = server.args
    if (Path(command).name.lower() not in {"docker", "docker.exe"} or server.env
            or len(args) != 3 or args[:2] != ("start", "-ai")
            or re.fullmatch(r"[0-9a-f]{64}", args[2]) is None):
        raise ValueError("审批文件系统必须通过 stdio 绑定完整的 Docker 容器 ID")
    container_id = args[2]
    if any(
        other is not server and other.enabled and other.transport == "stdio" and container_id in other.args
        for other in other_servers
    ):
        raise ValueError("审批文件容器不得通过其他 MCP 服务重复暴露")

    # Inspect the same default Docker context as the stdio transport. The full ID fixes mounts
    # across reconnects. The deployment still owns which Filesystem program runs in the container.
    env = {key: value for key, value in os.environ.items() if key.upper() in _DOCKER_DISCOVERY_ENV}
    try:
        inspected = subprocess.run(
            [command, "inspect", "--type", "container", "--format", '{"id":{{json .Id}},"mounts":{{json .Mounts}}}',
             container_id],
            check=True, capture_output=True, timeout=5, env=env,
        )
        container = _DockerContainer.model_validate_json(inspected.stdout)
        root = PurePosixPath(directory.root)
        mounted = tuple(mount for mount in container.mounts if mount.destination == root)
        if (container.id != container_id or len(mounted) != 1 or mounted[0].type != "bind"
                or not mounted[0].writable or not Path(mounted[0].source).is_absolute()
                or not Path(mounted[0].source).samefile(directory.host_path)):
            raise ValueError("审批文件容器的工作区挂载与授权目录不一致")
        for mount in container.mounts:
            if mount is mounted[0]:
                continue
            if root.is_relative_to(mount.destination) or mount.destination.is_relative_to(root):
                raise ValueError("审批文件容器的工作区挂载有目录覆盖")
            if mount.writable and (mount.type not in {"bind", "tmpfs"} or (
                mount.type == "bind" and _same_or_overlapping(Path(mount.source), directory.host_path)
            )):
                raise ValueError("审批文件容器额外的可写挂载与工作区重叠或无法核实")
    except (OSError, subprocess.SubprocessError, ValidationError) as exc:
        raise ValueError("无法核实审批文件容器的工作区挂载") from exc


class _WorkspaceToolPort:
    def __init__(
        self, gateway: ToolGateway, source: MCPToolSource,
        bindings: dict[str, ToolBindingIdentity], prompts: PromptCatalog, directory: WorkspaceDirectoryBinding,
    ) -> None:
        self._gateway = gateway
        self._source = source
        self._bindings = bindings
        self._prompts = prompts
        self._directory = directory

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

    def validate_paths(self, change: WorkspaceChange) -> None:
        root = PurePosixPath(self._directory.root)
        try:
            device = self._directory.host_path.stat().st_dev
            for path in change_paths(change):
                parts = PurePosixPath(path).relative_to(root).parts
                if not parts or not all(_host_component(part) for part in parts):
                    raise ValueError("操作路径无法对应到宿主文件")
                target = self._directory.host_path
                for index, part in enumerate(parts):
                    target /= part
                    try:
                        info = target.lstat()
                    except FileNotFoundError:
                        # An earlier item can create the missing parent or target.
                        break
                    mode = info.st_mode
                    is_plain_file = index + 1 == len(parts) and stat.S_ISREG(mode) and info.st_nlink == 1
                    if (info.st_dev != device or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                            or not (stat.S_ISDIR(mode) or is_plain_file)):
                        raise ValueError("工作区操作只允许访问绑定目录内无链接的普通文件和目录")
        except (OSError, ValueError) as exc:
            raise PermissionError("工作区操作路径无法核实") from exc

    def dispatch(self, change: WorkspaceChange, scope: ExecutionScope, *,
                 origin: ModelToolOrigin, tool_call_id: str, command_digest: str) -> Outcome:
        definition = self._resolve(change.kind)
        if definition is None:
            return "blocked"
        arguments = change.model_dump(exclude={"kind"})
        context = ToolGatewayContext(execution_scope=scope, execution_mode="direct", source_platform="web",
                                     tool_call_id=tool_call_id, origin=origin)
        preflight = self._gateway.interaction_preflight(definition, arguments, context)
        if preflight.status != "require_confirmation":
            return "blocked"
        approval = ApprovedToolDispatch(command_digest=command_digest, scope=scope, origin=origin,
            tool_call_id=tool_call_id, tool_name=definition.name, binding=definition.binding,
            arguments_digest=canonical_digest(arguments), policy_digest=preflight.policy_digest)
        result = self._gateway.invoke(definition, arguments, context, approval=approval)
        if result["ok"]:
            return "applied"
        return "blocked" if result.get("error_kind") in {"not_executed", "permission", "invalid_param"} else "unknown"


def _host_component(part: str) -> bool:
    component = Path(part)
    return component.name == part and (
        os.name != "nt" or not (component.is_reserved() or part.endswith((".", " ")))
    )


@dataclass(frozen=True, slots=True)
class WorkspaceOperations:
    approval: WorkspaceChangeBinding
    source: MCPToolSource
    bindings: dict[str, ToolBindingIdentity]
    directory: WorkspaceDirectoryBinding


def workspace_changes(
    settings: Settings, mcp_sources: tuple[MCPToolSource, ...], *,
    deployment: WorkspaceDeployment, prompts: PromptCatalog,
) -> WorkspaceOperations | None:
    binding = deployment.approval_binding
    if binding is None or "workspace" not in settings.root_plugins:
        return None
    directory = binding.directory
    if directory is None or directory.access != "approval":
        raise ValueError("工作区变更要求逐项批准的部署目录")
    server = next((item for item in settings.mcp.servers
                   if item.server_id == directory.mcp_server_id and item.enabled), None)
    if server is None or server.transport != "stdio":
        raise ValueError("工作区变更要求独立的 stdio 文件系统 Server")
    source = next((item for item in mcp_sources if item.server_id == directory.mcp_server_id), None)
    if source is None:
        raise ValueError("工作区变更要求已装配的文件系统 Server")
    _verify_container_binding(server, directory, settings.mcp.servers)
    if any(mapping.remote_name not in _WORKSPACE_OPERATIONS and (
        mapping.business_effect != "read" or mapping.remote_name not in _FILESYSTEM_READ_OPERATIONS
    ) for mapping in server.tools):
        raise ValueError("审批文件服务器不得映射其他可变更文件的操作")
    names = {kind: mcp_tool_name(source.server_id, kind) for kind in _WORKSPACE_OPERATIONS}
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
    approval = WorkspaceChangeBinding(
        principal=binding.principal, session_id=binding.session_id, root=directory.root,
        digest=canonical_digest({
            "workspace": binding.model_dump(mode="json"), "provider": server.model_dump(mode="json"),
            "operations": {kind: identity.stable_contract().model_dump(mode="json")
                           for kind, identity in bindings.items()},
        }),
    )
    return WorkspaceOperations(approval, source, bindings, directory)


def workspace_tools(
    operations: WorkspaceOperations | None, policies: SandboxPolicyService,
    registry: ToolRegistry, stages: ToolStages, limits: ToolLimits,
    policy: PolicyEvaluator, decisions: PolicyDecisionRecorder, audit: ToolAuditSink,
    journal: SessionData, prompts: PromptCatalog,
) -> Iterator[PluginContribution]:
    if operations is None:
        yield PluginContribution()
        return
    gateway = ToolGateway(
        stages=stages, limits=limits, current=lambda _: registry.allows(WORKSPACE_CHANGES),
        policy_engine=policy, policy_decisions=decisions, audit_sink=audit, prompts=prompts,
    )
    try:
        port = _WorkspaceToolPort(gateway, operations.source, operations.bindings, prompts, operations.directory)
        service = WorkspaceChangeService(operations.approval, port, journal, policies)
        yield PluginContribution(
            local=((service.tool_handler(prompts), (("workspace_changes", service.tool_capability),)),),
            parent=ParentServices(workspace_changes=service),
        )
    finally:
        gateway.close()
