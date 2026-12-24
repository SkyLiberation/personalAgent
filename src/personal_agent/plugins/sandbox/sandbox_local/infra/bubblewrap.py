"""Translate a verified workspace policy into a Linux mount namespace."""

import os
import shutil
import sys
from pathlib import Path, PurePosixPath
from subprocess import DEVNULL, TimeoutExpired, run

from personal_agent.application.workspace.sandbox import (
    INPUTS_ROOT,
    SCRATCH_ROOT,
    EffectiveSandboxPolicy,
)
from personal_agent.infra.workspace.directories import (
    LocalDirectory,
    WorkspaceUnavailable,
)


class BubblewrapSandbox:
    def __init__(self, *, private_data: Path, hidden_directories: tuple[Path, ...],
                 shared: LocalDirectory | None, allow_network: bool) -> None:
        bwrap = shutil.which("bwrap")
        self._bwrap = str(Path(bwrap).resolve(strict=True)) if sys.platform == "linux" and bwrap else ""
        self._allow_network = allow_network
        self.available = bool(self._bwrap) and _probe_runner(self._bwrap, allow_network)
        self._hidden = {private_data.resolve(), *(path.resolve() for path in hidden_directories)}
        if Path("/") in self._hidden:
            raise ValueError("The host root cannot be a hidden Bash directory")
        self._shared = shared
        if self._shared is not None:
            if any(path.is_relative_to(self._shared.path) or self._shared.path.is_relative_to(path)
                   for path in self._hidden):
                raise ValueError("The authorized Bash workspace contains a hidden directory")

    def confine_compute(self, executable: Path, arguments: tuple[str, ...]) -> list[str]:
        """Pure compute has no workspace, host environment or network, even in a writable session."""
        if not self.available:
            raise WorkspaceUnavailable("本机进程沙箱不可用")
        prefix = [self._bwrap, "--unshare-all", "--die-with-parent", "--clearenv",
                  "--cap-drop", "ALL", "--dev", "/dev", "--proc", "/proc"]
        for library in ("/lib", "/lib64", "/usr/lib", "/usr/lib64"):
            if Path(library).is_dir():
                prefix.extend(("--ro-bind", library, library))
        return [*prefix, "--ro-bind", str(executable.resolve(strict=True)), "/runtime",
                "--remount-ro", "/", "--chdir", "/", "--", "/runtime", *arguments]

    def confine(self, argv: tuple[str, ...], *, policy: EffectiveSandboxPolicy, inputs: Path,
                scratch: Path | None, relative_workdir: str) -> list[str]:
        if not self.available:
            raise WorkspaceUnavailable("本机进程沙箱不可用")
        if (scratch is not None) != (policy.scratch.identity is not None):
            raise WorkspaceUnavailable("任务盘不匹配已冻结的沙箱")
        input_root = policy.inputs.logical_root
        workspace = policy.shared
        scratch_root = policy.scratch
        workdir = workspace.logical_root if workspace else input_root
        prefix = [self._bwrap]
        if not self._allow_network:
            prefix.append("--unshare-net")
        if Path(INPUTS_ROOT).is_dir() and not (workspace and workdir.startswith("/case")):
            prefix.extend(("--ro-bind", "/", "/"))
        else:
            # Bubblewrap must be able to create /workspace when the host has no mountpoint.
            for entry in sorted(Path("/").iterdir()):
                path = str(entry)
                if path in {"/dev", "/proc", SCRATCH_ROOT, INPUTS_ROOT} or (
                    workspace and (workdir == path or workdir.startswith(path + "/")) and path == "/case"
                ):
                    continue
                if entry.is_symlink():
                    prefix.extend(("--symlink", os.readlink(entry), path))
                elif entry.is_file() or entry.is_dir():
                    prefix.extend(("--ro-bind", path, path))
        prefix.extend(("--dev", "/dev", "--unshare-pid", "--proc", "/proc", "--die-with-parent",
                     "--tmpfs", SCRATCH_ROOT))
        for path in sorted(self._hidden):
            if path.is_dir() and not path.is_relative_to(SCRATCH_ROOT) and self._hidden.isdisjoint(path.parents):
                prefix.extend(("--tmpfs", str(path)))
        if workspace is not None:
            prefix.extend(("--tmpfs", INPUTS_ROOT))
        prefix.extend(("--ro-bind", str(inputs), input_root))
        if scratch is not None:
            prefix.extend(("--bind" if scratch_root.writable else "--ro-bind", str(scratch), SCRATCH_ROOT))
        elif not scratch_root.writable:
            prefix.extend(("--remount-ro", SCRATCH_ROOT))
        if workspace is not None:
            if self._shared is None or self._shared.identity != workspace.identity:
                raise WorkspaceUnavailable("共享目录不匹配已冻结的沙箱")
            prefix.extend(("--bind" if workspace.writable else "--ro-bind", str(self._shared.verify()), workdir))
            prefix.extend(("--remount-ro", INPUTS_ROOT))
        prefix.extend(("--remount-ro", "/"))
        return [*prefix, "--chdir", str(PurePosixPath(workdir) / relative_workdir), "--", *argv]


def _probe_runner(bwrap: str, allow_network: bool) -> bool:
    """Check required kernel and mount facilities before accepting launches."""
    network = [] if allow_network else ["--unshare-net"]
    try:
        result = run(
            [bwrap, *network, "--ro-bind", "/", "/", "--dev", "/dev", "--unshare-pid",
             "--proc", "/proc", "--die-with-parent", "--tmpfs", "/tmp", "--remount-ro", "/tmp",
             "--", "/bin/true"],
            stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL, timeout=5, check=False,
        )
    except (OSError, TimeoutExpired):
        return False
    return result.returncode == 0
