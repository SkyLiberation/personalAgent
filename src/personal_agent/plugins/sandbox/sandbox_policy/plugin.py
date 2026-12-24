"""Install the common sandbox policy and its authenticated session controls."""

from personal_agent.application.bash_execution.lifecycle import BashLifecycle
from personal_agent.application.conversation.workspace_file_tools import (
    WorkspaceFileContribution,
)
from personal_agent.application.workspace.sandbox import (
    SandboxLeases,
    SandboxSelectionStore,
)
from personal_agent.infra.workspace.deployment import WorkspaceDeployment
from personal_agent.infra.workspace.directories import LocalWorkspaceDirectories
from personal_agent.orchestration.plugin_api import Plugin

from .host import SessionSandbox
from .policy import SandboxPolicyService


def policies(deployment: WorkspaceDeployment, selections: SandboxSelectionStore, leases: SandboxLeases,
             directories: LocalWorkspaceDirectories) -> SandboxPolicyService:
    return SandboxPolicyService(deployment.bindings, selections, leases, directories.identity)


def session_sandbox(policies: SandboxPolicyService, directories: LocalWorkspaceDirectories,
                    lifecycle: BashLifecycle, files: WorkspaceFileContribution | None) -> SessionSandbox:
    return SessionSandbox(policies, directories, lifecycle, files)


PLUGIN = Plugin(host_services=(policies, session_sandbox))
