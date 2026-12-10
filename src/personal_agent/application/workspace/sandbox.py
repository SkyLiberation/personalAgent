"""Scope-bound sandbox policy and session mode transitions."""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, SessionId

SandboxMode = Literal["read-only", "workspace-write"]
SandboxPurpose = Literal["inputs", "scratch", "shared"]
SessionFence = Callable[[AuthenticatedPrincipal, SessionId], AbstractContextManager[None]]

INPUTS_ROOT = "/workspace"
SHARED_INPUTS_ROOT = "/workspace/inputs"
SCRATCH_ROOT = "/tmp"


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SandboxSelection(_Record):
    mode: SandboxMode
    revision: int = Field(ge=0)


class SandboxModeChange(_Record):
    mode: SandboxMode
    expected_revision: int = Field(ge=0)


class SandboxModeView(_Record):
    selection: SandboxSelection
    maximum: SandboxMode


class SandboxRevisionConflict(ValueError):
    def __init__(self, current: SandboxModeView) -> None:
        super().__init__("会话沙箱模式已经修改")
        self.current = current


class SandboxBusy(BlockingIOError):
    pass


class SandboxModeUnavailable(ValueError):
    pass


class WorkspaceDirectoryBinding(_Record):
    host_path: Path
    root: str = Field(pattern=r"^(?:/case(?:/[a-z][a-z0-9_-]*)*|/workspace(?:/[a-z][a-z0-9_-]*)+)$")
    access: Literal["read-only", "workspace-write", "approval"]
    mcp_server_id: str | None = Field(default=None, min_length=1)
    single_writer: bool = False

    @model_validator(mode="after")
    def validate_directory(self) -> "WorkspaceDirectoryBinding":
        if not self.host_path.is_absolute() or self.host_path.parent == self.host_path:
            raise ValueError("共享工作区必须是宿主机上的绝对子目录")
        if self.root == SHARED_INPUTS_ROOT or self.root.startswith(SHARED_INPUTS_ROOT + "/"):
            raise ValueError("共享工作区不能占用冻结输入目录")
        if self.root.startswith("/case") and self.access != "approval":
            raise ValueError("/case 保留给逐项批准的工作区")
        if self.access == "approval" and self.mcp_server_id is None:
            raise ValueError("审批工作区必须绑定具名 MCP 文件服务器")
        return self


class WorkspaceBinding(_Record):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]+$", max_length=128)
    principal: AuthenticatedPrincipal
    session_id: SessionId
    default_mode: SandboxMode = "read-only"
    maximum_mode: SandboxMode = "read-only"
    task_workspace: bool = False
    directory: WorkspaceDirectoryBinding | None = None

    @model_validator(mode="after")
    def validate_default(self) -> "WorkspaceBinding":
        if self.default_mode == "workspace-write" and self.maximum_mode == "read-only":
            raise ValueError("会话沙箱的默认模式超出部署上限")
        return self


class TaskWorkspaceAccess(_Record):
    task_id: str = Field(min_length=1)
    predecessor_turn_ids: tuple[str, ...]


class SandboxRoot(_Record):
    logical_root: str
    writable: bool
    purpose: SandboxPurpose
    identity: str


class EffectiveSandboxPolicy(_Record):
    mode: SandboxMode
    revision: int = Field(ge=0)
    binding_digest: str
    roots: tuple[SandboxRoot, ...]

    @property
    def digest(self) -> str:
        return canonical_digest(self.model_dump(mode="json"))

    def root(self, purpose: SandboxPurpose) -> SandboxRoot | None:
        return next((root for root in self.roots if root.purpose == purpose), None)


class SandboxSelectionStore(Protocol):
    def get(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SandboxSelection | None: ...

    def save(self, principal: AuthenticatedPrincipal, session_id: SessionId,
             selection: SandboxSelection, *, expected_revision: int) -> bool: ...


class WorkspacePolicies:
    def __init__(
        self, bindings: tuple[WorkspaceBinding, ...], selections: SandboxSelectionStore,
        fence: SessionFence, identity: Callable[[WorkspaceBinding, SandboxPurpose], str | None],
        *, bash_owner: Callable[[ExecutionScope], ExecutionScope],
    ) -> None:
        self._bindings = {(item.principal, item.session_id): item for item in bindings}
        self._selections = selections
        self._fence = fence
        self._identity = identity
        self.bash_owner = bash_owner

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
        with self._fence(principal, session_id):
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
        return self._fence(principal, session_id)

    def exact_edit_allowed(self, scope: ExecutionScope, root: SandboxRoot) -> bool:
        if not root.writable or root.identity == "command-local":
            return False
        if root.purpose != "shared":
            return root.purpose == "scratch"
        binding = self.binding(scope)
        return bool(binding and binding.directory and binding.directory.single_writer)

    def resolve(self, scope: ExecutionScope) -> EffectiveSandboxPolicy:
        binding = self.binding(scope)
        view = self.view(scope.principal, scope.session_id) if scope.session_id is not None else None
        selection = view.selection if view is not None else SandboxSelection(mode="read-only", revision=0)
        writable = selection.mode == "workspace-write"
        directory = binding.directory if binding is not None else None
        task_identity = self._identity(binding, "scratch") if binding is not None else None
        roots = [
            SandboxRoot(logical_root=SHARED_INPUTS_ROOT if directory is not None else INPUTS_ROOT,
                        writable=False, purpose="inputs", identity="frozen-inputs"),
            SandboxRoot(logical_root=SCRATCH_ROOT, purpose="scratch",
                        writable=writable and (task_identity is not None or binding is None or not binding.task_workspace),
                        identity=task_identity or "command-local"),
        ]
        if directory is not None and binding is not None:
            identity = self._identity(binding, "shared")
            if identity is None:
                raise PermissionError("共享工作区身份不可用")
            roots.append(SandboxRoot(logical_root=directory.root, purpose="shared",
                                    writable=writable and directory.access == "workspace-write",
                                    identity=identity))
        return EffectiveSandboxPolicy(
            mode=selection.mode, revision=selection.revision, roots=tuple(roots),
            binding_digest=canonical_digest(binding.model_dump(mode="json") if binding else {
                "principal": scope.principal.model_dump(mode="json"), "session_id": scope.session_id,
            }),
        )

    def resolve_bash(self, scope: ExecutionScope) -> EffectiveSandboxPolicy:
        return self.resolve(self.bash_owner(scope))

    @contextmanager
    def dispatch(self, scope: ExecutionScope, expected: EffectiveSandboxPolicy) -> Iterator[None]:
        if scope.session_id is None:
            raise PermissionError("沙箱派发需要已绑定的会话")
        with self._fence(scope.principal, scope.session_id):
            if self.resolve(scope) != expected:
                raise PermissionError("会话沙箱授权已改变，请按最新权限重新提交工具调用")
            yield
