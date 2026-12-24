"""Resolve physical file targets against the accepted session policy."""

from dataclasses import dataclass

from personal_agent.application.bash_execution.lifecycle import BashLifecycle
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.ports import ConversationRevisionStore
from personal_agent.application.conversation.resource_projection import (
    bash_workspace_files,
)
from personal_agent.application.conversation.workspace_file_tools import (
    WorkspaceFileContribution,
)
from personal_agent.application.conversation.workspace_records import (
    task_workspace_access,
)
from personal_agent.application.workspace.files import (
    WorkspaceDirectory,
    WorkspaceFiles,
    WorkspaceFileTarget,
)
from personal_agent.application.workspace.sandbox import EffectiveSandboxPolicy
from personal_agent.capabilities.events import CapabilityEvents
from personal_agent.infra.workspace.deployment import WorkspaceDeployment
from personal_agent.infra.workspace.directories import LocalWorkspaceDirectories
from personal_agent.infra.workspace.files import LocalWorkspaceFiles
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.plugin_api import Plugin
from personal_agent.plugins.sandbox.sandbox_policy.policy import SandboxPolicyService


@dataclass(frozen=True, slots=True)
class WorkspaceFileRoots:
    policies: SandboxPolicyService
    directories: LocalWorkspaceDirectories
    journal: ConversationRevisionStore

    def resolve(self, trace: InteractionTrace, policy: EffectiveSandboxPolicy,
                target: WorkspaceFileTarget) -> WorkspaceDirectory:
        scope = ExecutionScope(principal=trace.principal, session_id=trace.session_id, turn_id=trace.turn_id)
        binding = self.policies.binding(scope)
        root = next((root for root in policy.file_roots
                     if (root.logical_root, root.identity) == (target.logical_root, target.root_identity)), None)
        if binding is None or root is None:
            raise PermissionError("目录不匹配已接纳的沙箱授权")
        directory = None
        if root == policy.shared:
            directory = self.directories.shared(binding)
        elif (task := self.directories.task(binding)) is not None:
            inputs = bash_workspace_files(trace, self.journal)
            directory = task.prepare(scope, task_workspace_access(trace, self.journal),
                                     frozenset(file.resource_ref for file in inputs))
        if directory is None or directory.identity != root.identity:
            raise PermissionError("目录不匹配已接纳的沙箱授权")
        return WorkspaceDirectory(logical_root=root.logical_root, path=directory.path, identity=directory.identity,
                                  can_create=root.can_create,
                                  can_replace=root.can_replace,
                                  physical_identity=directory.physical)


def workspace_files(settings: Settings, journal: ConversationRevisionStore, prompts: PromptCatalog,
                    policies: SandboxPolicyService, directories: LocalWorkspaceDirectories,
                    deployment: WorkspaceDeployment, events: CapabilityEvents,
                    lifecycle: BashLifecycle) -> WorkspaceFileContribution | None:
    if "files" not in settings.root_plugins or not deployment.bindings:
        return None

    def before_mutation(owner: ExecutionScope) -> None:
        if owner.session_id is None:
            raise PermissionError("工作区写入需要所属会话")
        if not policies.allows_parallel_dispatch(owner):
            lifecycle.retire_session(owner.principal, owner.session_id)

    return WorkspaceFileContribution(
        files=WorkspaceFiles(LocalWorkspaceFiles(settings.data_dir / "workspace_observations.sqlite3"), events),
        policies=policies, journal=journal, directory=WorkspaceFileRoots(policies, directories, journal).resolve,
        prompts=prompts, before_mutation=before_mutation,
        allow_child_write=settings.deferred_work.workspace_dir is None and settings.deferred_work.child_read_tools is None,
    )


PLUGIN = Plugin(host_services=(workspace_files,))
