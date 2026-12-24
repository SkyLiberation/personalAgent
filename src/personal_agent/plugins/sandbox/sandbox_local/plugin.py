"""Bind the deployment, physical roots and local enforcement adapters."""

from personal_agent.application.bash_execution.models import BashExecutionProfile
from personal_agent.application.workspace.sandbox import ProcessSandbox, SandboxLeases
from personal_agent.infra.workspace.deployment import (
    WorkspaceDeployment,
    load_workspace_deployment,
)
from personal_agent.infra.workspace.directories import LocalWorkspaceDirectories
from personal_agent.kernel.config import Settings
from personal_agent.orchestration.plugin_api import Plugin

from .infra.bubblewrap import BubblewrapSandbox
from .infra.leases import LocalSandboxLeases


def deployment(settings: Settings) -> WorkspaceDeployment:
    path = settings.workspace_sandbox_config_path
    config = load_workspace_deployment(path) if path else WorkspaceDeployment()
    if settings.deferred_work.workspace_dir is not None and config.approval_binding is not None:
        raise ValueError("共享子任务写入与独立工作区确认不能指向同一运行配置")
    return config


def directories(settings: Settings, config: WorkspaceDeployment) -> LocalWorkspaceDirectories:
    return LocalWorkspaceDirectories(settings.data_dir / "workspace_tasks", config.bindings, private_data=settings.data_dir)


def leases(settings: Settings) -> SandboxLeases:
    return LocalSandboxLeases(settings.data_dir / "workspace_locks")


def process_sandbox(settings: Settings, profile: BashExecutionProfile | None,
                    directories: LocalWorkspaceDirectories) -> ProcessSandbox | None:
    if profile is None:
        return None
    shared = directories.shared(profile.workspace_binding) if profile.workspace_binding else None
    return BubblewrapSandbox(private_data=settings.data_dir, hidden_directories=profile.hidden_directories,
                             shared=shared, allow_network=profile.allow_network)


PLUGIN = Plugin(host_services=(deployment, directories, leases, process_sandbox))
