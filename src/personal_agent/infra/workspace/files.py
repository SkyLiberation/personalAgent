"""Descriptor-relative UTF-8 I/O over deployment-bound workspace directories."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing, contextmanager
from hashlib import sha256
import os
from pathlib import Path, PurePosixPath
import sqlite3
import stat
import sys
from uuid import uuid4

from personal_agent.application.workspace.files import (
    WorkspaceDirectory,
    WorkspaceMutationCommand,
    WorkspaceEditResult,
    WorkspaceWriteResult,
    WriteFileArguments,
    WorkspaceFileError,
    WorkspaceFileTarget,
)


class LocalWorkspaceFiles:
    def __init__(self, observations_path: Path) -> None:
        self._observations_path = observations_path
        observations_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(observations_path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS file_observations (
                    directory_identity TEXT NOT NULL,
                    observation_scope TEXT NOT NULL,
                    relative_path TEXT NOT NULL,
                    digest TEXT NOT NULL,
                    PRIMARY KEY (directory_identity, observation_scope, relative_path)
                )
            """)

    def version(self, target: WorkspaceFileTarget) -> str | None:
        with closing(sqlite3.connect(self._observations_path)) as db:
            row = db.execute(
                "SELECT digest FROM file_observations WHERE directory_identity = ? AND observation_scope = ? AND relative_path = ?",
                (target.root_identity, target.observation_scope, target.relative_path),
            ).fetchone()
        return row[0] if row else None

    def observe(self, target: WorkspaceFileTarget, digest: str) -> None:
        with closing(sqlite3.connect(self._observations_path)) as db, db:
            db.execute("""
                INSERT INTO file_observations (directory_identity, observation_scope, relative_path, digest) VALUES (?, ?, ?, ?)
                ON CONFLICT (directory_identity, observation_scope, relative_path) DO UPDATE SET digest = excluded.digest
            """, (target.root_identity, target.observation_scope, target.relative_path, digest))

    def forget(self, identity: str) -> None:
        with closing(sqlite3.connect(self._observations_path)) as db, db:
            db.execute("DELETE FROM file_observations WHERE directory_identity = ?", (identity,))

    def read(self, directory: WorkspaceDirectory, target: WorkspaceFileTarget) -> bytes:
        try:
            with _parent(directory, target) as (parent, name), _read_file(parent, name) as (content, _):
                return content
        except OSError as error:
            raise WorkspaceFileError("unreadable") from error

    def mutate(
        self, directory: WorkspaceDirectory, command: WorkspaceMutationCommand,
    ) -> WorkspaceEditResult | WorkspaceWriteResult:
        args = command.arguments
        create = command.expected_version is None
        if not (directory.can_create if create else directory.can_replace):
            raise WorkspaceFileError("permission", kind="permission")
        try:
            with _parent(directory, command.target, create=create) as (parent, name):
                before = None
                if create:
                    if not isinstance(args, WriteFileArguments):
                        raise WorkspaceFileError("unobserved")
                    content = args.content.encode("utf-8")
                else:
                    with _read_file(parent, name) as (current, before):
                        if sha256(current).hexdigest() != command.expected_version:
                            raise _stale()
                        if isinstance(args, WriteFileArguments):
                            current.decode("utf-8")
                            content = args.content.encode("utf-8")
                        else:
                            filesystem = os.fstatvfs(parent)
                            content, count = args.replace(current, max_bytes=filesystem.f_bavail * filesystem.f_frsize)
                digest = sha256(content).hexdigest()
                if isinstance(args, WriteFileArguments):
                    result = WorkspaceWriteResult(
                        file_path=args.file_path, operation="create" if create else "update", content_digest=digest,
                    )
                else:
                    result = WorkspaceEditResult(file_path=args.file_path, replacements=count, content_digest=digest)
                _publish(directory, command.target, parent, name, before, content)
                return result
        except FileNotFoundError as error:
            raise _stale() from error
        except OSError as error:
            raise WorkspaceFileError("write_failed") from error


def _stale() -> WorkspaceFileError:
    return WorkspaceFileError("stale")


def _identity(metadata: os.stat_result) -> tuple[int, int]:
    return metadata.st_dev, metadata.st_ino


@contextmanager
def _parent(
    directory: WorkspaceDirectory, target: WorkspaceFileTarget, *, create: bool = False,
) -> Iterator[tuple[int, str]]:
    if sys.platform != "linux" or directory.physical_identity is None:
        raise WorkspaceFileError("platform", kind="not_executed")
    if (directory.logical_root, directory.identity) != (target.logical_root, target.root_identity):
        raise WorkspaceFileError("permission", kind="permission")
    relative = PurePosixPath(target.relative_path)
    if not relative.parts or relative.is_absolute() or ".." in relative.parts:
        raise WorkspaceFileError("permission", kind="permission")

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        parent = os.open(directory.path, flags)
    except OSError as error:
        raise WorkspaceFileError("directory", kind="not_executed") from error
    try:
        root_identity = _identity(os.fstat(parent))
        if root_identity != directory.physical_identity:
            raise WorkspaceFileError("permission", kind="permission")
        for part in relative.parts[:-1]:
            if create:
                try:
                    os.mkdir(part, mode=0o755, dir_fd=parent)
                except FileExistsError:
                    pass
                else:
                    os.fsync(parent)
            try:
                next_parent = os.open(part, flags, dir_fd=parent)
            except FileNotFoundError:
                raise
            except NotADirectoryError as error:
                raise WorkspaceFileError("parent", kind="invalid_param") from error
            except OSError as error:
                raise WorkspaceFileError("permission", kind="permission") from error
            os.close(parent)
            parent = next_parent
            if os.fstat(parent).st_dev != root_identity[0]:
                raise WorkspaceFileError("permission", kind="permission")
        yield parent, relative.name
    finally:
        os.close(parent)


@contextmanager
def _read_file(parent: int, name: str) -> Iterator[tuple[bytes, os.stat_result]]:
    try:
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    except FileNotFoundError:
        raise
    except OSError as error:
        raise WorkspaceFileError("unreadable") from error
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode) or before.st_dev != os.fstat(parent).st_dev or before.st_nlink != 1:
            raise WorkspaceFileError("regular_file")
        content = stream.read()
        after = os.fstat(descriptor)
        if _file_version(before) != _file_version(after):
            raise _stale()
        yield content, after


def _file_version(metadata: os.stat_result) -> tuple[tuple[int, int], int, int, int, int]:
    return _identity(metadata), metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns, metadata.st_nlink


def _publish(
    directory: WorkspaceDirectory, target: WorkspaceFileTarget, parent: int, name: str,
    before: os.stat_result | None, content: bytes,
) -> None:
    temporary = f".pa-write-{uuid4().hex}"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode=0o600, dir_fd=parent)
    published = False
    try:
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(content)
                if before is not None:
                    os.fchmod(stream.fileno(), stat.S_IMODE(before.st_mode))
                stream.flush()
                os.fsync(stream.fileno())
                with _parent(directory, target) as (current, current_name):
                    if _identity(os.fstat(current)) != _identity(os.fstat(parent)):
                        raise _stale()
                    if before is None:
                        # Link only if absent. A competing creator must never lose its file.
                        try:
                            os.link(f"/proc/self/fd/{stream.fileno()}", name, dst_dir_fd=parent, follow_symlinks=True)
                        except FileExistsError as error:
                            raise WorkspaceFileError("exists", kind="invalid_param") from error
                    else:
                        if _file_version(before) != _file_version(os.stat(current_name, dir_fd=current, follow_symlinks=False)):
                            raise _stale()
                        os.replace(temporary, name, src_dir_fd=parent, dst_dir_fd=parent)
                    published = True
                    if _identity(os.stat(name, dir_fd=parent, follow_symlinks=False)) != _identity(os.fstat(stream.fileno())):
                        raise RuntimeError("Workspace publication target changed")
        finally:
            if not published or before is None:
                os.unlink(temporary, dir_fd=parent)
        os.fsync(parent)
    except OSError as error:
        if published:
            raise RuntimeError("Workspace publication could not be confirmed") from error
        raise
