"""Workspace file versions, scoped reads, full writes and exact edits."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from personal_agent.capabilities.events import CapabilityEvents, FileAccess
from personal_agent.application.text_edit import LiteralTextEdit
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool import ToolErrorKind

from .sandbox import EffectiveSandboxPolicy


WORKSPACE_READ = "workspace_read"
WORKSPACE_GREP = "workspace_grep"
WORKSPACE_EDIT = "workspace_edit"
WORKSPACE_WRITE = "write"
FileDigest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
_PAGE_CHARACTERS = 3000


class _FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


@dataclass(frozen=True, slots=True)
class WorkspaceDirectory:
    logical_root: str
    path: Path
    identity: str
    can_create: bool
    can_replace: bool
    physical_identity: tuple[int, int] | None = None


class WorkspaceFileTarget(_FrozenModel):
    logical_root: str
    root_identity: str
    observation_scope: str
    relative_path: str

    @classmethod
    def resolve(cls, file_path: str, policy: EffectiveSandboxPolicy, *, write: bool) -> WorkspaceFileTarget:
        file = PurePosixPath(file_path)
        if (not file.is_absolute() or file.as_posix() != file_path or "\\" in file_path
                or ".." in file.parts or any(ord(character) < 32 for character in file_path)):
            raise WorkspaceFileError("invalid_path", kind="invalid_param")
        root = max(
            (root for root in policy.file_roots if file.is_relative_to(root.logical_root)),
            key=lambda root: len(root.logical_root), default=None,
        )
        if root is None or root.identity is None or write and not root.writable:
            raise WorkspaceFileError("permission", kind="permission")
        relative = file.relative_to(root.logical_root)
        if not relative.parts:
            raise WorkspaceFileError("regular_file", kind="invalid_param")
        return cls(
            logical_root=root.logical_root, root_identity=root.identity, observation_scope=policy.binding_digest,
            relative_path=relative.as_posix(),
        )


class WorkspaceReadCursor(_FrozenModel):
    file_path: str
    start_line: int
    limit: int
    start_column: int


class WorkspaceReadLine(_FrozenModel):
    line: int
    text: str
    start_column: int
    line_length: int


class WorkspaceReadResult(_FrozenModel):
    file_path: str
    total_lines: int
    lines: tuple[WorkspaceReadLine, ...]
    next_read: WorkspaceReadCursor | None
    content_digest: FileDigest


class WriteFileArguments(_FrozenModel):
    file_path: str = Field(min_length=1, max_length=4096, strict=True,
                           description="Absolute file path under an allowed root, including the filename.")
    content: str = Field(strict=True, description="Complete UTF-8 text. An empty string writes an empty file.")

    @model_validator(mode="after")
    def validate_text(self) -> WriteFileArguments:
        if not self.file_path.strip():
            raise ValueError("file_path must name a file")
        self.file_path.encode("utf-8")
        self.content.encode("utf-8")
        return self


WorkspaceMutationArguments = WriteFileArguments | LiteralTextEdit


class WorkspaceMutationCommand(_FrozenModel):
    scope: ExecutionScope
    request_digest: FileDigest
    policy: EffectiveSandboxPolicy
    target: WorkspaceFileTarget
    expected_version: FileDigest | None
    arguments: WorkspaceMutationArguments

    @model_validator(mode="after")
    def validate_target(self) -> WorkspaceMutationCommand:
        if self.target != WorkspaceFileTarget.resolve(self.arguments.file_path, self.policy, write=True):
            raise ValueError("File target does not match the accepted workspace path")
        if isinstance(self.arguments, LiteralTextEdit) and self.expected_version is None:
            raise ValueError("An edit requires an observed file version")
        return self

    @property
    def digest(self) -> str:
        return canonical_digest(self.model_dump(mode="json"))


class WorkspaceWriteResult(_FrozenModel):
    file_path: str
    operation: Literal["create", "update"]
    content_digest: FileDigest


class WorkspaceEditResult(_FrozenModel):
    file_path: str
    replacements: int = Field(gt=0)
    content_digest: FileDigest


class WorkspaceMutationReceipt(_FrozenModel):
    command_digest: FileDigest
    status: Literal["succeeded", "failed", "unknown"]
    result: WorkspaceEditResult | WorkspaceWriteResult | None = None
    error: str | None = None
    error_kind: ToolErrorKind | None = None

    @model_validator(mode="after")
    def validate_status(self) -> WorkspaceMutationReceipt:
        if self.status == "succeeded":
            if self.result is None or self.error is not None or self.error_kind is not None:
                raise ValueError("a completed mutation requires a result")
        elif (self.result is not None or self.error is None or self.error_kind is None
              or (self.status == "unknown") != (self.error_kind == "unknown")):
            raise ValueError("an unsuccessful mutation requires a matching error")
        return self


class WorkspaceFileError(Exception):
    """A deterministic failure known before a file replacement."""

    def __init__(
        self, code: Literal[
            "invalid_path", "permission", "exists", "parent", "write_failed", "regular_file", "unobserved", "stale",
            "platform", "directory", "unreadable", "start_line", "start_column",
        ], *, kind: ToolErrorKind = "unrecoverable", total_lines: int | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.kind = kind
        self.total_lines = total_lines


class WorkspaceFilePort(Protocol):
    def read(self, directory: WorkspaceDirectory, target: WorkspaceFileTarget) -> bytes: ...
    def mutate(self, directory: WorkspaceDirectory, command: WorkspaceMutationCommand) -> WorkspaceEditResult | WorkspaceWriteResult: ...
    def version(self, target: WorkspaceFileTarget) -> str | None: ...
    def observe(self, target: WorkspaceFileTarget, digest: str) -> None: ...
    def forget(self, identity: str) -> None: ...


class WorkspaceFiles:
    def __init__(self, port: WorkspaceFilePort, events: CapabilityEvents) -> None:
        self._events = events
        self._port = port

    def snapshot(self, directory: WorkspaceDirectory, target: WorkspaceFileTarget, *,
                 scope: ExecutionScope, call_id: str) -> bytes:
        return self._events.invoke(FileAccess(scope, call_id, "read"), lambda: self._port.read(directory, target))

    def expected_version(self, target: WorkspaceFileTarget, arguments: WorkspaceMutationArguments) -> str | None:
        version = self._port.version(target)
        if version is None and isinstance(arguments, LiteralTextEdit):
            raise WorkspaceFileError("unobserved")
        return version

    def mutate(
        self, directory: WorkspaceDirectory, command: WorkspaceMutationCommand, *, call_id: str,
    ) -> WorkspaceEditResult | WorkspaceWriteResult:
        operation = "write" if isinstance(command.arguments, WriteFileArguments) else "edit"
        return self._events.invoke(FileAccess(command.scope, call_id, operation),
                                   lambda: self._port.mutate(directory, command))

    def observe(self, target: WorkspaceFileTarget, digest: str) -> None:
        self._port.observe(target, digest)

    def forget(self, identity: str) -> None:
        self._port.forget(identity)


def read_workspace_page(content: bytes, cursor: WorkspaceReadCursor) -> WorkspaceReadResult:
    digest = sha256(content).hexdigest()
    text = content.decode("utf-8").replace("\r\n", "\n")
    lines = text.removesuffix("\n").split("\n") if text else []
    if cursor.start_line > max(1, len(lines)):
        raise WorkspaceFileError("start_line", kind="invalid_param", total_lines=len(lines))
    if cursor.start_column > len(lines[cursor.start_line - 1] if lines else "") + 1:
        raise WorkspaceFileError("start_column", kind="invalid_param")

    remaining = _PAGE_CHARACTERS - len(cursor.file_path)
    last = min(len(lines), cursor.start_line + cursor.limit - 1)
    next_line, next_column = last + 1, 1
    output = []
    for number in range(cursor.start_line, last + 1):
        column = cursor.start_column if number == cursor.start_line else 1
        original = lines[number - 1]
        excerpt = original[column - 1:]
        # Leave room for the line's JSON fields even when the file contains only empty lines.
        overhead = max(18, len(str(number)) + 3)
        count = min(len(excerpt), max(0, remaining - overhead))
        if count or not excerpt:
            output.append(WorkspaceReadLine(
                line=number, text=excerpt[:count], start_column=column, line_length=len(original),
            ))
        if count < len(excerpt):
            next_line, next_column = number, column + count
            break
        remaining -= overhead + count
        if remaining <= 0:
            next_line = number + 1
            break
    return WorkspaceReadResult(
        file_path=cursor.file_path, total_lines=len(lines), lines=tuple(output), content_digest=digest,
        next_read=cursor.model_copy(update={"start_line": next_line, "start_column": next_column})
        if next_line <= len(lines) else None,
    )
