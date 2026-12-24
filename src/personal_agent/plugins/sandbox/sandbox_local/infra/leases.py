"""Single-host shared dispatch and exclusive session transitions."""

import errno
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from personal_agent.application.workspace.sandbox import SandboxBusy
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId


@dataclass(frozen=True, slots=True)
class LocalSandboxLeases:
    directory: Path

    @contextmanager
    def acquire(self, principal: AuthenticatedPrincipal, session_id: SessionId, *, shared: bool) -> Iterator[None]:
        key = canonical_digest({"principal": principal.model_dump(mode="json"), "session_id": session_id})
        self.directory.mkdir(parents=True, exist_ok=True)
        # Independent open descriptions also contend between threads. Close releases the lease.
        with (self.directory / f"{key}.lock").open("a+b") as stream:
            try:
                if os.name == "nt":
                    import msvcrt

                    # No native Bash here. Keep file operations exclusive.
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
                    fcntl.flock(stream.fileno(), mode | fcntl.LOCK_NB)
            except OSError as error:
                if error.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                    raise SandboxBusy("会话仍有沙箱操作正在执行") from error
                raise
            yield
