"""Bind the workspace policy, directory owner and session execution fence."""

from contextlib import contextmanager
from pathlib import Path

from personal_agent.application.conversation.bash_authorization import (
    require_bash_authorization,
)
from personal_agent.application.conversation.errors import ConversationWriterBusy
from personal_agent.application.conversation.models import (
    DelegatedTurnSource,
    InteractionTrace,
)
from personal_agent.application.conversation.resource_projection import (
    bash_workspace_files,
)
from personal_agent.application.conversation.workspace_records import (
    task_workspace_access,
)
from personal_agent.application.workspace.files import (
    WorkspaceDirectory,
    WorkspaceFileTarget,
)
from personal_agent.application.workspace.sandbox import (
    EffectiveSandboxPolicy,
    SandboxBusy,
    SandboxSelectionStore,
    WorkspaceBinding,
    WorkspacePolicies,
)
from personal_agent.infra.workspace.deployment import (
    WorkspaceDeployment,
    load_workspace_deployment,
)
from personal_agent.infra.workspace.directories import LocalWorkspaceDirectories
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
    SessionId,
)
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData
from personal_agent.plugins.core.session_data.journal_lock import exclusive_run_lock


class WorkspaceSandbox:
    def __init__(self, data_dir: Path, deployment_path: Path | None, journal: ReadonlySessionData,
                 selections: SandboxSelectionStore) -> None:
        self._journal = journal
        self.deployment = load_workspace_deployment(deployment_path) if deployment_path else WorkspaceDeployment()
        self.bash_authorization = self.deployment.bash_authorization()
        self.directories = LocalWorkspaceDirectories(
            data_dir / "workspace_tasks", self.deployment.bindings, private_data=data_dir,
        )
        locks = (data_dir / "workspace_locks").resolve()

        @contextmanager
        def session_fence(principal: AuthenticatedPrincipal, session_id: SessionId):
            key = canonical_digest({"principal": principal.model_dump(mode="json"), "session_id": session_id})
            lock = locks / f"{key}.lock"
            try:
                with exclusive_run_lock(str(lock), lock):
                    yield
            except ConversationWriterBusy as error:
                raise SandboxBusy("会话仍有沙箱操作正在执行") from error

        self.policies = WorkspacePolicies(
            self.deployment.bindings, selections, session_fence, self.directories.identity,
            bash_owner=self._bash_workspace_owner,
        )

    def _bash_workspace_owner(self, scope: ExecutionScope) -> ExecutionScope:
        if not (scope.session_id or "").startswith("child_"):
            return scope
        trace = self._journal.get(scope.turn_id) if scope.turn_id is not None else None
        if (trace is None or trace.principal != scope.principal or trace.session_id != scope.session_id
                or not isinstance(trace.input_source, DelegatedTurnSource)):
            raise PermissionError("子轮缺少可信委托来源")
        require_bash_authorization(trace, self.bash_authorization, self._journal)
        parent = trace.input_source.parent
        return ExecutionScope(principal=parent.principal, session_id=parent.session_id, turn_id=parent.turn_id)

    @property
    def approval_binding(self) -> WorkspaceBinding | None:
        return next((binding for binding in self.deployment.bindings
                     if binding.directory and binding.directory.access == "approval"), None)

    def file_directory(self, trace: InteractionTrace, policy: EffectiveSandboxPolicy,
                       target: WorkspaceFileTarget) -> WorkspaceDirectory:
        scope = ExecutionScope(principal=trace.principal, session_id=trace.session_id, turn_id=trace.turn_id)
        binding = self.policies.binding(scope)
        root = next((root for root in policy.roots
                     if (root.logical_root, root.identity) == (target.logical_root, target.root_identity)), None)
        if binding is None or root is None:
            raise PermissionError("目录不匹配已接纳的沙箱授权")
        directory = None
        if root.purpose == "shared":
            directory = self.directories.shared(binding)
        elif root.purpose == "scratch" and (task := self.directories.task(binding)) is not None:
            inputs = bash_workspace_files(trace, self._journal, input_scope="task")
            directory = task.prepare(scope, task_workspace_access(trace, self._journal),
                                     frozenset(file.resource_ref for file in inputs))
        if directory is None or directory.identity != root.identity:
            raise PermissionError("目录不匹配已接纳的沙箱授权")
        return WorkspaceDirectory(logical_root=root.logical_root, path=directory.path, identity=directory.identity,
                                  writable=self.policies.exact_edit_allowed(scope, root),
                                  physical_identity=directory.physical)
