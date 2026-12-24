"""Immutable workspace authorizations and sandbox adapter contracts."""

from contextlib import AbstractContextManager
from pathlib import Path
from typing import Annotated, Literal, Protocol

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId

SandboxMode = Literal["read-only", "workspace-write"]
DirectoryPurpose = Literal["scratch", "shared"]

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


def _check_shared_path(value: str) -> str:
    if value == SHARED_INPUTS_ROOT or value.startswith(SHARED_INPUTS_ROOT + "/"):
        raise ValueError("共享工作区不能占用冻结输入目录")
    return value


SharedPath = Annotated[
    str, Field(pattern=r"^(?:/case(?:/[a-z][a-z0-9_-]*)*|/workspace(?:/[a-z][a-z0-9_-]*)+)$"),
    AfterValidator(_check_shared_path),
]


class WorkspaceDirectoryBinding(_Record):
    host_path: Path
    root: SharedPath
    access: Literal["read-only", "workspace-write", "approval"]
    mcp_server_id: str | None = Field(default=None, min_length=1)
    single_writer: bool = False

    @property
    def supports_shared_access(self) -> bool:
        return self.mcp_server_id is None and not self.single_writer and self.access != "approval"

    @model_validator(mode="after")
    def validate_directory(self) -> "WorkspaceDirectoryBinding":
        if not self.host_path.is_absolute() or self.host_path.parent == self.host_path:
            raise ValueError("共享工作区必须是宿主机上的绝对子目录")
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
    identity: str | None = Field(default=None, min_length=1)
    single_writer: bool = False

    @property
    def can_create(self) -> bool:
        return self.writable and self.identity is not None

    @property
    def can_replace(self) -> bool:
        return self.can_create and self.single_writer


class SharedSandboxRoot(SandboxRoot):
    logical_root: SharedPath
    identity: str = Field(min_length=1)


class EffectiveSandboxPolicy(_Record):
    mode: SandboxMode
    revision: int = Field(ge=0)
    binding_digest: str
    scratch: SandboxRoot
    shared: SharedSandboxRoot | None

    @model_validator(mode="after")
    def validate_roots(self) -> "EffectiveSandboxPolicy":
        if self.scratch.logical_root != SCRATCH_ROOT or self.scratch.single_writer != (self.scratch.identity is not None):
            raise ValueError("临时目录只有绑定任务盘时才具有单写者身份")
        if self.mode == "read-only" and any(root.writable for root in self.roots):
            raise ValueError("只读模式不能授予写入权限")
        return self

    @property
    def inputs(self) -> SandboxRoot:
        return SandboxRoot(logical_root=SHARED_INPUTS_ROOT if self.shared else INPUTS_ROOT, writable=False)

    @property
    def roots(self) -> tuple[SandboxRoot, ...]:
        roots = (self.inputs, self.scratch)
        return (*roots, self.shared) if self.shared else roots

    @property
    def file_roots(self) -> tuple[SandboxRoot, ...]:
        return tuple(root for root in self.roots if root.identity is not None)

    @property
    def digest(self) -> str:
        return canonical_digest(self.model_dump(mode="json"))


class SandboxSelectionStore(Protocol):
    def get(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> SandboxSelection | None: ...

    def save(self, principal: AuthenticatedPrincipal, session_id: SessionId,
             selection: SandboxSelection, *, expected_revision: int) -> bool: ...


class SandboxLeases(Protocol):
    def acquire(self, principal: AuthenticatedPrincipal, session_id: SessionId, *,
                shared: bool) -> AbstractContextManager[None]: ...


class ProcessSandbox(Protocol):
    def confine_compute(self, executable: Path, arguments: tuple[str, ...]) -> list[str]: ...

    @property
    def available(self) -> bool: ...

    def confine(self, argv: tuple[str, ...], *, policy: EffectiveSandboxPolicy, inputs: Path,
                scratch: Path | None, relative_workdir: str) -> list[str]: ...
