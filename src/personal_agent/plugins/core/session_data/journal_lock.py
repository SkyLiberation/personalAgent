"""Single-host, reentrant exclusion for one durable interaction's writers."""

import errno
import os
from contextlib import contextmanager
from pathlib import Path
from threading import Lock, RLock
from weakref import WeakValueDictionary

from personal_agent.application.conversation.errors import ConversationWriterBusy


class _RunLock:
    def __init__(self) -> None:
        self.lock = RLock()
        self.depth = 0


_registry_guard = Lock()
_registry: WeakValueDictionary[str, _RunLock] = WeakValueDictionary()


@contextmanager
def exclusive_run_lock(key: str, path: Path | None, *, blocking: bool = False, read_only: bool = False):
    with _registry_guard:
        state = _registry.setdefault(key, _RunLock())
    if not state.lock.acquire(blocking=blocking):
        raise ConversationWriterBusy(
            "interaction run is already being processed"
        )
    stream = None
    try:
        if state.depth == 0 and path is not None:
            if not read_only:
                path.parent.mkdir(parents=True, exist_ok=True)
            stream = path.open("rb" if read_only else "a+b")
            try:
                if os.name == "nt":
                    import msvcrt

                    if not read_only and path.stat().st_size == 0:
                        stream.write(b"\0")
                        stream.flush()
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                if error.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                    raise ConversationWriterBusy(
                        "interaction run is already being processed"
                    ) from error
                raise
        state.depth += 1
        try:
            yield
        finally:
            state.depth -= 1
            if stream is not None:
                if os.name == "nt":
                    import msvcrt

                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
    finally:
        if stream is not None:
            stream.close()
        state.lock.release()
