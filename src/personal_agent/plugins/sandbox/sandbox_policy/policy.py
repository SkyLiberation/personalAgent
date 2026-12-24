"""Resolve grants on the owning session and revalidate them under a dispatch lease."""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager

from personal_agent.application.workspace.sandbox import (
    SCRATCH_ROOT,
    DirectoryPurpose,
    EffectiveSandboxPolicy,
    SandboxLeases,
    SandboxModeChange,
    SandboxModeUnavailable,
    SandboxModeView,
    SandboxRevisionConflict,
    SandboxRoot,
    SandboxSelection,
    SandboxSelectionStore,
    SharedSandboxRoot,
    WorkspaceBinding,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
    SessionId,
)


class SandboxPolicyService:
    def __init__(
        self, bindings: tuple[WorkspaceBinding, ...], selections: SandboxSelectionStore,
        leases: SandboxLeases, identity: Callable[[WorkspaceBinding, DirectoryPurpose], str | None],
    ) -> None:
        self._bindings = {(item.principal, item.session_id): item for item in bindings}
        self._selections = selections
        self._leases = leases
        self._identity = identity

    def binding(self, scope: ExecutionScope) -> WorkspaceBinding | None:
        return self.binding_for(scope.principal, scope.session_id) if scope.session_id is not None else None

    def binding_for(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> WorkspaceBinding | None:
        return self._bindings.get((principal, session_id))

    def view(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SandboxModeView | None:
        binding = self.binding_for(principal, session_id)
        if binding is None:
            return None
        selection = self._selections.get(principal, session_id)
        if selection is None:
            selection = SandboxSelection(mode=binding.default_mode, revision=0)
        elif binding.maximum_mode == "read-only" and selection.mode == "workspace-write":
            selection = SandboxSelection(mode="read-only", revision=selection.revision)
        return SandboxModeView(selection=selection, maximum=binding.maximum_mode)

    def change(
        self, principal: AuthenticatedPrincipal, session_id: SessionId, request: SandboxModeChange, *,
        stop_idle_work: Callable[[], None],
    ) -> SandboxModeView:
        with self.exclusive(principal, session_id):
            current = self.view(principal, session_id)
            if current is None:
                raise SandboxModeUnavailable("该会话未绑定沙箱")
            if current.selection.revision != request.expected_revision:
                raise SandboxRevisionConflict(current)
            if request.mode == "workspace-write" and current.maximum == "read-only":
                raise SandboxModeUnavailable("此部署仅授权只读模式")
            if request.mode == current.selection.mode:
                return current
            stop_idle_work()
            next_selection = SandboxSelection(mode=request.mode, revision=request.expected_revision + 1)
            if not self._selections.save(principal, session_id, next_selection,
                                         expected_revision=request.expected_revision):
                raise SandboxRevisionConflict(self.view(principal, session_id) or current)
            return SandboxModeView(selection=next_selection, maximum=current.maximum)

    def exclusive(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> AbstractContextManager[None]:
        return self._leases.acquire(principal, session_id, shared=False)

    def allows_parallel_dispatch(self, scope: ExecutionScope) -> bool:
        binding = self.binding(scope)
        return bool(binding and not binding.task_workspace and binding.directory and binding.directory.supports_shared_access)

    def can_delegate_create(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> bool:
        binding = self.binding_for(principal, session_id)
        directory = binding.directory if binding else None
        if directory is None or directory.access != "workspace-write" or not directory.supports_shared_access:
            return False
        view = self.view(principal, session_id)
        return view is not None and view.selection.mode == "workspace-write"

    def resolve(self, scope: ExecutionScope) -> EffectiveSandboxPolicy:
        binding = self.binding(scope)
        view = self.view(scope.principal, scope.session_id) if scope.session_id is not None else None
        selection = view.selection if view is not None else SandboxSelection(mode="read-only", revision=0)
        writable = selection.mode == "workspace-write"
        directory = binding.directory if binding is not None else None
        task_identity = self._identity(binding, "scratch") if binding is not None else None
        scratch = SandboxRoot(
            logical_root=SCRATCH_ROOT, identity=task_identity, single_writer=task_identity is not None,
            writable=writable and (task_identity is not None or binding is None or not binding.task_workspace),
        )
        shared = None
        if directory is not None and binding is not None:
            identity = self._identity(binding, "shared")
            if identity is None:
                raise PermissionError("共享工作区身份不可用")
            shared = SharedSandboxRoot(
                logical_root=directory.root, identity=identity, single_writer=directory.single_writer,
                writable=writable and directory.access == "workspace-write",
            )
        return EffectiveSandboxPolicy(
            mode=selection.mode, revision=selection.revision, scratch=scratch, shared=shared,
            binding_digest=canonical_digest(binding.model_dump(mode="json") if binding else {
                "principal": scope.principal.model_dump(mode="json"), "session_id": scope.session_id,
            }),
        )

    @contextmanager
    def dispatch(self, scope: ExecutionScope, expected: EffectiveSandboxPolicy) -> Iterator[None]:
        if scope.session_id is None:
            raise PermissionError("沙箱派发需要已绑定的会话")
        with self._leases.acquire(scope.principal, scope.session_id, shared=self.allows_parallel_dispatch(scope)):
            if self.resolve(scope) != expected:
                raise PermissionError("会话沙箱授权已改变，请按最新权限重新提交工具调用")
            yield
