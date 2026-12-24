"""Own approved host directory identities and retained task directories."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
import shutil

from pydantic import BaseModel, ConfigDict

from personal_agent.application.workspace.sandbox import DirectoryPurpose, TaskWorkspaceAccess, WorkspaceBinding
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import ExecutionScope


class WorkspaceUnavailable(PermissionError):
    pass


def write_record(path: Path, value: BaseModel) -> None:
    pending = path.with_suffix(".pending")
    pending.write_text(value.model_dump_json(), encoding="utf-8")
    pending.replace(path)


def physical_identity(path: Path) -> tuple[int, int]:
    if path.resolve(strict=True) != path or not path.is_dir():
        raise WorkspaceUnavailable("目录不是部署绑定的实体目录")
    info = path.stat()
    return info.st_dev, info.st_ino


@dataclass(frozen=True, slots=True)
class LocalDirectory:
    path: Path
    physical: tuple[int, int]

    @classmethod
    def bind(cls, path: Path) -> "LocalDirectory":
        return cls(path, physical_identity(path))

    @property
    def identity(self) -> str:
        return f"{self.physical[0]}:{self.physical[1]}"

    def verify(self) -> Path:
        if physical_identity(self.path) != self.physical:
            raise WorkspaceUnavailable("工作区目录身份已改变")
        return self.path


class _TaskState(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: str
    turn_id: str
    inputs: frozenset[ResourceRef]
    directory_identity: str


class LocalTaskWorkspace:
    def __init__(self, directory: Path, binding: WorkspaceBinding) -> None:
        self.binding = binding
        self.directory = directory
        self.record = directory / "workspace.json"
        self.closed = directory / "closed"
        self.inputs = directory / "inputs"
        scratch = directory / "scratch"
        if not self.closed.exists():
            scratch.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.scratch = LocalDirectory.bind(scratch) if scratch.is_dir() else None

    def close(self, forget: Callable[[str], None]) -> None:
        path = self.directory.resolve(strict=True)
        if path != self.directory:
            raise WorkspaceUnavailable("任务盘位于异常目录")
        scratch_present = self.scratch is not None and self.scratch.path.exists()
        identity = self.scratch.identity if scratch_present else None
        if scratch_present:
            self.scratch.verify()
        if self.record.is_file():
            state = _TaskState.model_validate_json(self.record.read_bytes())
            if identity is not None and state.directory_identity != identity:
                raise WorkspaceUnavailable("任务盘目录身份已改变")
            identity = state.directory_identity
        self.closed.touch(exist_ok=True)
        if identity is not None:
            forget(identity)
        for disposable in (path / "scratch", self.inputs):
            if disposable.exists():
                if disposable.parent != path or disposable.resolve(strict=True) != disposable:
                    raise WorkspaceUnavailable("任务盘包含不受信任的根")
                shutil.rmtree(disposable)
        self.record.unlink(missing_ok=True)
        self.scratch = None

    def prepare(self, scope: ExecutionScope, access: TaskWorkspaceAccess,
                inputs: frozenset[ResourceRef]) -> LocalDirectory:
        if (scope.turn_id is None or scope.session_id != self.binding.session_id
                or scope.principal != self.binding.principal):
            raise WorkspaceUnavailable("任务盘不属于当前会话")
        if self.closed.exists() or self.scratch is None:
            raise WorkspaceUnavailable("任务盘已关闭")
        self.scratch.verify()
        if self.record.is_file():
            state = _TaskState.model_validate_json(self.record.read_bytes())
            if (state.task_id != access.task_id
                    or state.turn_id not in (scope.turn_id, *access.predecessor_turn_ids)
                    or state.directory_identity != self.scratch.identity
                    or not state.inputs.issubset(inputs)):
                raise WorkspaceUnavailable("任务盘的前驱或输入授权已改变")
        elif any(self.scratch.path.iterdir()):
            raise WorkspaceUnavailable("无法确认原任务盘的身份")
        write_record(self.record, _TaskState(task_id=access.task_id, turn_id=scope.turn_id, inputs=inputs,
                                             directory_identity=self.scratch.identity))
        return self.scratch


class LocalWorkspaceDirectories:
    def __init__(self, root: Path, bindings: tuple[WorkspaceBinding, ...], *, private_data: Path) -> None:
        self._shared: dict[str, LocalDirectory] = {}
        self._tasks: dict[str, LocalTaskWorkspace] = {}
        root = root.resolve()
        private_data = private_data.resolve()
        for binding in bindings:
            if binding.directory is not None:
                path = binding.directory.host_path
                host = LocalDirectory.bind(path)
                ancestor_ids = _ancestors(host.path)
                if any((host.physical in _ancestors(other.path) or other.physical in ancestor_ids
                        or host.physical == other.physical) for other in self._shared.values()):
                    raise ValueError("部署的共享目录不得重复或相互覆盖")
                # The application's private state cannot be a tool-visible directory.
                if private_data.is_relative_to(path) or path.is_relative_to(private_data):
                    raise ValueError("共享目录与 Runtime 私有数据重叠")
                self._shared[binding.id] = host
            if binding.task_workspace:
                identity = canonical_digest({"binding_id": binding.id, "session_id": binding.session_id,
                                             "principal": binding.principal.model_dump(mode="json")})
                self._tasks[binding.id] = LocalTaskWorkspace(root / identity, binding)

    def shared(self, binding: WorkspaceBinding) -> LocalDirectory | None:
        directory = self._shared.get(binding.id)
        if directory is not None:
            directory.verify()
        return directory

    def task(self, binding: WorkspaceBinding) -> LocalTaskWorkspace | None:
        return self._tasks.get(binding.id)

    def identity(self, binding: WorkspaceBinding, purpose: DirectoryPurpose) -> str | None:
        if purpose == "shared":
            directory = self.shared(binding)
            return directory.identity if directory is not None else None
        if purpose == "scratch":
            task = self.task(binding)
            if task is not None and not task.closed.exists() and task.scratch is not None:
                task.scratch.verify()
                return task.scratch.identity
        return None


def _ancestors(path: Path) -> set[tuple[int, int]]:
    return {physical_identity(parent) for parent in path.parents}
