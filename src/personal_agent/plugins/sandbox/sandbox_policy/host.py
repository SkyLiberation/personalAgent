"""Coordinate privileged session transitions with the resources they retire."""

from dataclasses import dataclass

from personal_agent.application.bash_execution.lifecycle import BashLifecycle
from personal_agent.application.conversation.errors import ConversationOperationNotFound
from personal_agent.application.conversation.workspace_file_tools import (
    WorkspaceFileContribution,
)
from personal_agent.application.workspace.sandbox import (
    SandboxModeChange,
    SandboxModeUnavailable,
    SandboxModeView,
)
from personal_agent.infra.workspace.directories import (
    LocalWorkspaceDirectories,
    WorkspaceUnavailable,
)
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId

from .policy import SandboxPolicyService


@dataclass(frozen=True, slots=True)
class SessionSandbox:
    policies: SandboxPolicyService
    directories: LocalWorkspaceDirectories
    lifecycle: BashLifecycle
    files: WorkspaceFileContribution | None

    def mode(self, principal: AuthenticatedPrincipal, session_id: SessionId,
             change: SandboxModeChange | None) -> SandboxModeView:
        policies = self.policies
        view = policies.view(principal, session_id)
        if view is None or session_id.startswith("child_"):
            raise ConversationOperationNotFound("该会话未绑定沙箱")
        if change is None:
            return view
        return policies.change(principal, session_id, change,
                               stop_idle_work=lambda: self.lifecycle.retire_session(principal, session_id))

    def close_task_workspace(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None:
        binding = self.policies.binding_for(principal, session_id)
        task = self.directories.task(binding) if binding is not None else None
        if session_id.startswith("child_") or task is None or self.files is None:
            raise ConversationOperationNotFound("该会话未绑定任务盘")
        with self.policies.exclusive(principal, session_id):
            self.lifecycle.retire_session(principal, session_id)
            try:
                task.close(self.files.forget_workspace)
            except WorkspaceUnavailable as error:
                raise SandboxModeUnavailable(str(error)) from error
