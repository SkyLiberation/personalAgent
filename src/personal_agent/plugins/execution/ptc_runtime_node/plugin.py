"""Keep one isolated TypeScript heap per active turn and effective tool catalog."""

import json
import math
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from threading import Lock, Timer
from time import perf_counter
from typing import Literal

from dishka import AnyOf
from pydantic import BaseModel, ConfigDict, JsonValue, TypeAdapter, ValidationError

from personal_agent.application.workspace.sandbox import ProcessSandbox
from personal_agent.orchestration.plugin_api import Plugin
from personal_agent.plugins.core.session_store.store import SessionHooks, SessionRef
from personal_agent.plugins.execution.ptc.runtime import (
    Dispatch, Program, ProgramError, ProgramRuntime, ProgramScope,
)

MAX_FRAME = 128 * 1024 * 1024
CALLS_PER_MINUTE = 1024


class Frame(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Call(Frame):
    kind: Literal["call"]
    name: str
    args: dict[str, JsonValue]


class Result(Frame):
    kind: Literal["result"]
    output: str


class Failure(Frame):
    kind: Literal["error"]
    error: str


MESSAGE = TypeAdapter(Call | Result | Failure)


@dataclass(slots=True)
class _Owner:
    session: SessionRef
    scope: ProgramScope | None = None
    worker: subprocess.Popen | None = None
    busy: bool = False

    def stop(self) -> None:
        if self.worker is not None:
            self.worker.kill()
            self.worker.wait()
            self.worker.stdin.close()
            self.worker.stdout.close()
            self.worker = None


class NodeRuntime:
    def __init__(self, argv: list[str]) -> None:
        self._argv = argv
        self._lock = Lock()
        self._owners: dict[tuple[str, str], _Owner] = {}

    def created(self, session: SessionRef) -> None:
        with self._lock:
            key = session.principal.principal_id, session.session_id
            previous = self._owners.get(key)
            if previous is not None and not previous.busy:
                previous.stop()
            self._owners[key] = _Owner(session)

    def disposed(self, session: SessionRef) -> None:
        with self._lock:
            key = session.principal.principal_id, session.session_id
            owner = self._owners.get(key)
            if owner is not None and owner.session is session:
                del self._owners[key]
                if owner.busy:
                    owner.worker.kill()
                else:
                    owner.stop()

    def run(self, scope: ProgramScope, program: Program, names: tuple[str, ...], dispatch: Dispatch) -> str:
        key = scope.principal, scope.session
        with self._lock:
            owner = self._owners.get(key)
            if owner is None or owner.busy:
                raise ProgramError("Program session unavailable or busy")
            if owner.scope != scope:
                owner.stop()
            if owner.worker is None:
                owner.worker = subprocess.Popen(self._argv, env={}, cwd="/", stdin=subprocess.PIPE,
                                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            owner.scope = scope
            owner.busy = True
        seconds = program.timeoutMs / 1000
        deadline = perf_counter() + seconds
        timer = Timer(seconds, owner.worker.kill)
        timer.daemon = True
        timer.start()
        keep = False
        try:
            result = self._exchange(owner.worker, program, names, dispatch, deadline)
            keep = True
            if isinstance(result, Failure):
                raise ProgramError(result.error)
            return result.output
        finally:
            timer.cancel()
            timer.join()
            with self._lock:
                owner.busy = False
                if not keep or self._owners.get(key) is not owner or owner.worker.poll() is not None:
                    owner.stop()

    @staticmethod
    def _exchange(worker: subprocess.Popen, program: Program, names: tuple[str, ...],
                  dispatch: Dispatch, deadline: float) -> Result | Failure:
        remaining = math.ceil(CALLS_PER_MINUTE * program.timeoutMs / 60_000)
        frame = json.dumps({"code": program.code, "names": names}).encode()
        while True:
            if len(frame) >= MAX_FRAME:
                raise ProgramError("PTC message exceeds 128 MiB")
            worker.stdin.write(frame + b"\n")
            worker.stdin.flush()
            line = worker.stdout.readline(MAX_FRAME + 1)
            if perf_counter() >= deadline:
                raise ProgramError("PTC timeout")
            if not line or len(line) > MAX_FRAME:
                raise ProgramError("Node stopped or exceeded message limit")
            try:
                message = MESSAGE.validate_json(line)
            except ValidationError:
                raise ProgramError("Invalid PTC worker message") from None
            if not isinstance(message, Call):
                return message
            if remaining <= 0:
                raise ProgramError("PTC subcall limit exceeded")
            remaining -= 1
            frame = dispatch(message.name, message.args, deadline).model_dump_json().encode()


def runtime(sandbox: ProcessSandbox | None) -> AnyOf[NodeRuntime, ProgramRuntime]:
    node = shutil.which("node")
    if not node or sandbox is None or not sandbox.available:
        raise ValueError("ptc-runtime-node 需要 Node.js 24 和已启用的 Linux 进程沙箱")
    bootstrap = Path(__file__).with_name("worker.cjs").read_text(encoding="utf-8")
    argv = sandbox.confine_compute(Path(node), (
        "--permission", "--no-warnings", "--max-old-space-size=512", "-e", bootstrap,
    ))
    return NodeRuntime(argv)


def sessions(node: NodeRuntime) -> SessionHooks:
    return SessionHooks(created=node.created, disposed=node.disposed)


PLUGIN = Plugin(host_services=(runtime, sessions))
