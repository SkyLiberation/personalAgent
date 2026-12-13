"""Execute governed Bash calls through a native Linux bubblewrap sandbox."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, nullcontext
from datetime import datetime, timezone
from hashlib import sha256
import logging
import os
from pathlib import Path, PurePosixPath
from selectors import DefaultSelector, EVENT_READ
import shutil
import signal
from subprocess import DEVNULL, PIPE, Popen, TimeoutExpired, run
import sys
from threading import RLock
from time import monotonic
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict

from personal_agent.application.bash_execution.models import (
    BASH_DEFAULT_INPUTS_DIR,
    BASH_TEMP_DIR,
    BashBackendOutcome,
    BashExecSpec, canonical_digest,
    BashExecutionFact,
    BashExecutionProfile,
    Digest,
    ErrorCode,
    ProcessStatus,
)
from personal_agent.application.workspace.sandbox import SandboxBusy, WorkspacePolicies
from personal_agent.infra.workspace.directories import LocalWorkspaceDirectories, WorkspaceUnavailable, write_record
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, SessionId

from .persistent import PersistentBash, stop_process
from .inputs import publish_task_inputs, stage_inputs

if TYPE_CHECKING:
    from personal_agent.application.bash_execution.ports import BashInputLocator


logger = logging.getLogger(__name__)
_SettledStatus = Literal["succeeded", "failed", "timed_out", "output_limit", "cancelled"]
_CANCEL_POLL_SECONDS = 0.1


class ExecutionSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    spec: BashExecSpec
    digest: Digest

    @classmethod
    def freeze(cls, spec: BashExecSpec) -> "ExecutionSnapshot":
        return cls(spec=spec, digest=canonical_digest(spec.model_dump(mode="json")))

    def verified(self, command_digest: str) -> BashExecSpec:
        if self.spec.command_digest != command_digest or self != self.freeze(self.spec):
            raise ValueError("执行规格与目录或摘要不匹配")
        return self.spec


class _Result(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    command_digest: Digest
    fact: BashExecutionFact
    stdout_digest: Digest
    stderr_digest: Digest


class _PersistentLease(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    owner: str
    principal: AuthenticatedPrincipal
    session_id: SessionId
    policy_digest: Digest


class NativeBashExecutionBackend:
    def __init__(
        self, *, work_root: Path, profile: BashExecutionProfile,
        policies: WorkspacePolicies, directories: LocalWorkspaceDirectories,
        foreground_cancellation: Callable[[ExecutionScope], Callable[[], bool] | None],
        prompts: PromptCatalog = DEFAULT_PROMPTS,
    ) -> None:
        bwrap = shutil.which("bwrap")
        bash = shutil.which("bash")
        self._bwrap = str(Path(bwrap).resolve(strict=True)) if sys.platform == "linux" and bwrap else ""
        self._bash = str(Path(bash).resolve(strict=True)) if sys.platform == "linux" and bash else ""
        self.available = bool(self._bwrap and self._bash) and _probe_runner(self._bwrap, profile.allow_network)
        self._prompts = prompts
        self.work_root = work_root.resolve()
        if self.work_root.parent == Path("/"):
            raise ValueError("The Agent's private data directory must be below the host root")
        self.profile = profile
        self._policies = policies
        self._directories = directories
        self._foreground_cancellation = foreground_cancellation
        if profile.persistent_bash and not profile.task_workspace:
            raise ValueError("Persistent Bash requires an authorized task workspace")
        self._persistent = PersistentBash() if profile.persistent_bash else None
        self._persistent_policy: str | None = None
        self._persistent_owner = uuid4().hex
        self._persistent_lease = self.work_root / "persistent.json"
        self._verified_inputs = {}
        self._hidden = {self.work_root.parent, *(path.resolve() for path in profile.hidden_directories)}
        if Path("/") in self._hidden:
            raise ValueError("The host root cannot be a hidden Bash directory")
        self._shared = directories.shared(profile.workspace_binding) if profile.workspace_binding else None
        if self._shared is not None:
            if any(path.is_relative_to(self._shared.path) or self._shared.path.is_relative_to(path)
                   for path in self._hidden):
                raise ValueError("The authorized Bash workspace contains a hidden directory")
        if profile.allow_background and (self._shared is not None or profile.task_workspace):
            raise ValueError("Background Bash requires an isolated workspace per command")
        self._lock = RLock()

    def _root(self, command: BashExecSpec) -> Path:
        if (
            command.execution_scope.principal != self.profile.authorized_principal
            or command.deployment_digest != self.profile.deployment_digest
            or (command.task_workspace is not None) != self.profile.task_workspace
            or command.limits.timeout_seconds > self.profile.limits.timeout_seconds
            or command.limits.model_dump(exclude={"timeout_seconds"})
            != self.profile.limits.model_dump(exclude={"timeout_seconds"})
        ):
            raise PermissionError(self._prompts.render("bash_backend.deployment"))
        root = self.work_root / command.command_digest
        if root.is_symlink():
            raise ValueError(self._prompts.render("bash_backend.directory_symlink"))
        return root

    def _snapshot(self, root: Path, command: BashExecSpec) -> None:
        path = root / "command.json"
        if path.is_symlink() or ExecutionSnapshot.model_validate_json(
            path.read_bytes(), context=self._prompts,
        ).verified(root.name) != command:
            raise ValueError(self._prompts.render("bash_backend.job_command"))

    def execute(
        self, command: BashExecSpec, locate_input: BashInputLocator,
        *, run_deadline_at: datetime,
    ) -> BashBackendOutcome:
        if command.background:
            raise ValueError("Background Bash requires its worker dispatch path")
        return self._execute(command, locate_input, run_deadline_at=run_deadline_at,
                             cancellation_requested=self._foreground_cancellation(command.execution_scope))

    @contextmanager
    def background_claim(self, command: BashExecSpec) -> Iterator[bool]:
        from fcntl import LOCK_EX, LOCK_NB, flock

        if not self.profile.allow_background or self._persistent is not None or not command.background:
            raise PermissionError("Native Bash background execution is disabled")
        root = self._root(command)
        root.mkdir(parents=True, exist_ok=True)
        with (root / ".worker.lock").open("ab") as claim:
            try:
                flock(claim, LOCK_EX | LOCK_NB)
            except BlockingIOError:
                yield False
                return
            # The OS releases the claim on worker failure. The new owner may
            # reconcile dispatch, but cannot launch a new process for it.
            yield True

    def execute_background(
        self, command: BashExecSpec, locate_input: BashInputLocator, *,
        run_deadline_at: datetime, cancellation_requested: Callable[[], bool], on_started: Callable[[], None],
    ) -> BashBackendOutcome:
        if not self.profile.allow_background or self._persistent is not None or not command.background:
            raise PermissionError("Native Bash background execution is disabled")
        return self._execute(command, locate_input, run_deadline_at=run_deadline_at,
                             cancellation_requested=cancellation_requested, on_started=on_started)

    def _execute(
        self, command: BashExecSpec, locate_input: BashInputLocator, *,
        run_deadline_at: datetime, cancellation_requested: Callable[[], bool] | None = None,
        on_started: Callable[[], None] | None = None,
    ) -> BashBackendOutcome:
        with ExitStack() as dispatch:
            try:
                owner = self._policies.bash_owner(command.execution_scope)
                dispatch.enter_context(self._policies.dispatch(owner, command.sandbox_policy))
            except SandboxBusy:
                return _unavailable(status="failed", error_code="sandbox_busy", elapsed_seconds=0.0)
            except PermissionError:
                return _unavailable(status="failed", error_code="sandbox_policy_changed", elapsed_seconds=0.0)
            return self._dispatch(command, locate_input, run_deadline_at=run_deadline_at,
                                  cancellation_requested=cancellation_requested, on_started=on_started)

    def _dispatch(
        self, command: BashExecSpec, locate_input: BashInputLocator, *,
        run_deadline_at: datetime, cancellation_requested: Callable[[], bool] | None,
        on_started: Callable[[], None] | None,
    ) -> BashBackendOutcome:
        root = self._root(command)
        if command.deadline_at > run_deadline_at:
            raise ValueError(self._prompts.render("bash_backend.deployment"))
        # Background jobs are admitted only on the isolated profile and hold
        # their own cross-process claim. The foreground workspace lock still
        # guards persistent and shared workspace state.
        with (nullcontext() if command.background else self._lock):
            root.mkdir(parents=True, exist_ok=True)
            try:
                with (root / "command.json").open("x", encoding="utf-8") as stream:
                    stream.write(ExecutionSnapshot.freeze(command).model_dump_json())
            except FileExistsError:
                self._snapshot(root, command)
            output = root / "execution"
            try:
                output.mkdir()
            except FileExistsError:
                return self.reconcile(command)
            if not self.available:
                outcome = _unavailable(status="failed", error_code="sandbox_unavailable", elapsed_seconds=0.0)
                self._persist(output, command.command_digest, outcome)
                return outcome
            # Claim execution before launching. Parent death terminates the
            # namespace, and a missing settlement never authorizes a retry.
            inputs = root / "input"
            try:
                verified_inputs = self._verified_inputs if self._persistent is not None else None
                stage_inputs(inputs, command, locate_input, verified_inputs=verified_inputs)
                task = None
                scratch = None
                if command.task_workspace is not None and self.profile.workspace_binding is not None:
                    task = self._directories.task(self.profile.workspace_binding)
                    if task is None:
                        raise WorkspaceUnavailable("任务盘未装配")
                    directory = task.prepare(command.execution_scope, command.task_workspace,
                                             frozenset(item.resource_ref for item in command.inputs))
                    if directory.identity != command.sandbox_policy.root("scratch").identity:
                        raise WorkspaceUnavailable("任务盘身份已改变")
                    scratch = directory.verify()
            except (WorkspaceUnavailable, FileNotFoundError):
                outcome = _unavailable(status="failed", error_code="workspace_unavailable", elapsed_seconds=0.0)
            except Exception:
                logger.exception("Native Bash input staging failed for %s", command.command_digest)
                outcome = _unavailable(status="failed", error_code="execution_failed", elapsed_seconds=0.0)
            else:
                try:
                    outcome = self._run(command, inputs, scratch, stable_inputs=task.inputs if task else None,
                                        cancellation_requested=cancellation_requested, on_started=on_started)
                except SandboxBusy:
                    outcome = _unavailable(status="failed", error_code="sandbox_busy")
                except WorkspaceUnavailable:
                    outcome = _unavailable(status="failed", error_code="workspace_unavailable")
                except FileNotFoundError:
                    outcome = _unavailable(status="failed", error_code="sandbox_unavailable")
                except Exception:
                    logger.exception("Native Bash result unavailable for %s", command.command_digest)
                    return self.reconcile(command)
            finally:
                try:
                    shutil.rmtree(inputs)
                except FileNotFoundError:
                    pass
                except OSError:
                    logger.exception("Native Bash input cleanup failed for %s", command.command_digest)
            try:
                self._persist(output, command.command_digest, outcome)
            except OSError:
                logger.exception("Native Bash result could not be saved for %s", command.command_digest)
                return self.reconcile(command)
            return outcome

    def _argv(self, command: BashExecSpec, inputs: Path, scratch: Path | None, *,
              relative_workdir: str) -> list[str]:
        policy = command.sandbox_policy
        input_root = policy.root("inputs").logical_root
        workspace = policy.root("shared")
        scratch_root = policy.root("scratch")
        workdir = workspace.logical_root if workspace else input_root
        argv = [self._bwrap]
        if not self.profile.allow_network:
            argv.append("--unshare-net")
        if Path(BASH_DEFAULT_INPUTS_DIR).is_dir() and not (workspace and workdir.startswith("/case")):
            argv.extend(("--ro-bind", "/", "/"))
        else:
            # Bubblewrap must be able to create /workspace when the host has no mountpoint.
            for entry in sorted(Path("/").iterdir()):
                path = str(entry)
                if path in {"/dev", "/proc", BASH_TEMP_DIR, BASH_DEFAULT_INPUTS_DIR} or (
                    workspace and (workdir == path or workdir.startswith(path + "/")) and path == "/case"
                ):
                    continue
                if entry.is_symlink():
                    argv.extend(("--symlink", os.readlink(entry), path))
                elif entry.is_file() or entry.is_dir():
                    argv.extend(("--ro-bind", path, path))
        argv.extend(("--dev", "/dev", "--unshare-pid", "--proc", "/proc", "--die-with-parent",
                     "--tmpfs", BASH_TEMP_DIR))
        for path in sorted(self._hidden):
            if path.is_dir() and not path.is_relative_to(BASH_TEMP_DIR) and self._hidden.isdisjoint(path.parents):
                argv.extend(("--tmpfs", str(path)))
        if workspace is not None:
            argv.extend(("--tmpfs", BASH_DEFAULT_INPUTS_DIR))
        argv.extend(("--ro-bind", str(inputs), input_root))
        if scratch is not None:
            argv.extend(("--bind" if scratch_root.writable else "--ro-bind", str(scratch), BASH_TEMP_DIR))
        elif not scratch_root.writable:
            argv.extend(("--remount-ro", BASH_TEMP_DIR))
        if workspace is not None:
            if self._shared is None or self._shared.identity != workspace.identity:
                raise WorkspaceUnavailable("共享目录不匹配已冻结的沙箱")
            argv.extend(("--bind" if workspace.writable else "--ro-bind", str(self._shared.verify()), workdir))
            argv.extend(("--remount-ro", BASH_DEFAULT_INPUTS_DIR))
        argv.extend(("--remount-ro", "/"))
        argv.extend(("--chdir", str(PurePosixPath(workdir) / relative_workdir), "--", self._bash,
                     "--noprofile", "--norc"))
        if self._persistent is None:
            argv.append(f"{input_root}/command.sh")
        return argv

    def _run(
        self, command: BashExecSpec, inputs: Path, scratch: Path | None, *, stable_inputs: Path | None,
        cancellation_requested: Callable[[], bool] | None = None,
        on_started: Callable[[], None] | None = None,
    ) -> BashBackendOutcome:
        if cancellation_requested is not None and cancellation_requested():
            return _unavailable(status="cancelled", error_code="cancelled", elapsed_seconds=0.0)
        remaining = (command.deadline_at - datetime.now(timezone.utc)).total_seconds()
        if remaining <= 0:
            return _unavailable(status="timed_out", error_code="deadline")
        started = monotonic()
        deadline = started + min(remaining, command.limits.timeout_seconds)
        env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": BASH_TEMP_DIR,
               "TMPDIR": BASH_TEMP_DIR, "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}
        if self._persistent is not None:
            if stable_inputs is None:
                raise WorkspaceUnavailable("持久 Bash 缺少冻结输入目录")
            if self._persistent_policy != command.sandbox_policy.digest:
                self.close_persistent()
            publish_task_inputs(stable_inputs, inputs, command)
            argv = self._argv(command, stable_inputs, scratch, relative_workdir=".")
            self._claim_persistent(command)
            try:
                outcome = self._persistent.run(argv, env, command, started=started, deadline=deadline)
            finally:
                if not self._persistent.running:
                    self._persistent_lease.unlink(missing_ok=True)
                    self._persistent_policy = None
        else:
            argv = self._argv(command, inputs, scratch, relative_workdir=command.workdir)
            outcome = self._run_once(argv, env, command, started=started, deadline=deadline,
                                     cancellation_requested=cancellation_requested, on_started=on_started)
        return outcome

    @staticmethod
    def _run_once(
        argv: list[str], env: dict[str, str], command: BashExecSpec, *, started: float, deadline: float,
        cancellation_requested: Callable[[], bool] | None = None, on_started: Callable[[], None] | None = None,
    ) -> BashBackendOutcome:
        with Popen(argv, env=env, stdin=DEVNULL, stdout=PIPE, stderr=PIPE, start_new_session=True) as process:
            try:
                if on_started is not None:
                    try:
                        on_started()
                    except Exception:
                        logger.exception("Could not publish Bash launch evidence for %s", command.command_digest)
                status, stdout, stderr, truncated = _capture(
                    process, command, deadline, cancellation_requested=cancellation_requested,
                )
            finally:
                if process.poll() is None:
                    stop_process(process)
            exit_code = process.returncode
        if exit_code is not None and exit_code < 0:
            exit_code = 128 - exit_code
        fact = BashExecutionFact(
            status=status, process_exit_code=exit_code, elapsed_seconds=monotonic() - started,
            stdout_truncated="stdout" in truncated, stderr_truncated="stderr" in truncated,
            error_code={"succeeded": None, "failed": "execution_failed",
                        "timed_out": "deadline", "output_limit": "output_limit", "cancelled": "cancelled"}[status],
        )
        return BashBackendOutcome(execution=fact, stdout=stdout, stderr=stderr)

    @staticmethod
    def _persist(output: Path, digest: Digest, outcome: BashBackendOutcome) -> None:
        (output / "stdout.json").write_bytes(outcome.stdout)
        (output / "stderr.log").write_bytes(outcome.stderr)
        write_record(output / "result.json", _Result(
            command_digest=digest, fact=outcome.execution,
            stdout_digest=sha256(outcome.stdout).hexdigest(), stderr_digest=sha256(outcome.stderr).hexdigest(),
        ))

    def reconcile(self, command: BashExecSpec) -> BashBackendOutcome:
        root = self._root(command)
        output = root / "execution"
        record = output / "result.json"
        background = command.background
        with (nullcontext() if background else self._lock):
            if not record.is_file():
                # Native dispatch always creates this directory before launch.
                # Its absence proves there is no process to reclaim. With a
                # claim marker but no capture we have no equivalent proof.
                return _unavailable(holds_capacity=background and output.is_dir())
            try:
                self._snapshot(root, command)
                saved = _Result.model_validate_json(record.read_bytes())
                if saved.command_digest != command.command_digest:
                    raise ValueError(self._prompts.render("bash_recovery.capture_binding"))
            except (OSError, ValueError):
                if not background:
                    raise
                return _unavailable(holds_capacity=True)
            stdout_file, stderr_file = output / "stdout.json", output / "stderr.log"
            if stdout_file.is_file() and stderr_file.is_file():
                try:
                    stdout, stderr = stdout_file.read_bytes(), stderr_file.read_bytes()
                    if (len(stdout) > command.limits.stdout_bytes or len(stderr) > command.limits.stderr_bytes
                            or sha256(stdout).hexdigest() != saved.stdout_digest
                            or sha256(stderr).hexdigest() != saved.stderr_digest):
                        raise ValueError(self._prompts.render("bash_recovery.output_incomplete"))
                except (OSError, ValueError):
                    if not background:
                        raise
                else:
                    return BashBackendOutcome(execution=saved.fact, stdout=stdout, stderr=stderr)
            return BashBackendOutcome(execution=saved.fact.model_copy(update={"output_available": False}),
                                      stdout=b"", stderr=b"")

    def has_unsettled_execution(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> bool:
        for record in self.work_root.glob("*/command.json"):
            execution = record.parent / "execution"
            if not execution.exists() or (execution / "result.json").is_file():
                continue
            try:
                if record.is_symlink() or record.parent.is_symlink():
                    return True
                command = ExecutionSnapshot.model_validate_json(record.read_bytes(), context=self._prompts).verified(record.parent.name)
            except (OSError, ValueError):
                return True
            try:
                scope = self._policies.bash_owner(command.execution_scope)
            except PermissionError:
                return True
            if scope.principal == principal and scope.session_id == session_id:
                return True
        return False

    def _claim_persistent(self, command: BashExecSpec) -> None:
        scope = command.execution_scope
        if scope.session_id is None:
            raise WorkspaceUnavailable("持久 Bash 没有已绑定会话")
        expected = _PersistentLease(owner=self._persistent_owner, principal=scope.principal,
                                    session_id=scope.session_id, policy_digest=command.sandbox_policy.digest)
        if self._persistent_lease.is_file():
            try:
                existing = _PersistentLease.model_validate_json(self._persistent_lease.read_bytes())
            except (OSError, ValueError) as error:
                raise WorkspaceUnavailable("持久 Bash 的原宿主状态未知") from error
            if existing != expected:
                raise WorkspaceUnavailable("持久 Bash 的原宿主状态未知")
        else:
            write_record(self._persistent_lease, expected)
        self._persistent_policy = command.sandbox_policy.digest

    def close_session(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None:
        binding = self.profile.workspace_binding
        if binding is not None and binding.principal == principal and binding.session_id == session_id:
            self.close_persistent()

    def close_persistent(self) -> None:
        with self._lock:
            if self._persistent is not None:
                if self._persistent_lease.is_file():
                    try:
                        lease = _PersistentLease.model_validate_json(self._persistent_lease.read_bytes())
                    except (OSError, ValueError) as error:
                        raise SandboxBusy("无法确认旧 Bash 进程已退出") from error
                    if lease.owner != self._persistent_owner:
                        raise SandboxBusy("无法确认原宿主的持久 Bash 已退出")
                try:
                    self._persistent.close()
                except (OSError, TimeoutExpired) as error:
                    raise SandboxBusy("无法确认旧 Bash 进程已退出") from error
                self._persistent_lease.unlink(missing_ok=True)
                self._persistent_policy = None
                self._verified_inputs.clear()


def _capture(
    process: Popen[bytes], command: BashExecSpec, deadline: float,
    *, cancellation_requested: Callable[[], bool] | None = None,
) -> tuple[_SettledStatus, bytes, bytes, set[str]]:
    buffers = {"stdout": bytearray(), "stderr": bytearray()}
    limits = {"stdout": command.limits.stdout_bytes, "stderr": command.limits.stderr_bytes}
    truncated: set[str] = set()
    status: _SettledStatus = "timed_out"
    next_cancel_check = monotonic()
    with DefaultSelector() as selector:
        selector.register(process.stdout, EVENT_READ, "stdout")
        selector.register(process.stderr, EVENT_READ, "stderr")
        while not truncated:
            now = monotonic()
            remaining = deadline - now
            if remaining <= 0:
                break
            if cancellation_requested is not None and now >= next_cancel_check:
                next_cancel_check = now + _CANCEL_POLL_SECONDS
                if (process.poll() is None and cancellation_requested() and stop_process(process)
                        and process.returncode == -signal.SIGKILL):
                    status = "cancelled"
                    break
            timer = min(remaining, _CANCEL_POLL_SECONDS) if cancellation_requested is not None else remaining
            if not selector.get_map():
                try:
                    exit_code = process.wait(timeout=timer)
                except TimeoutExpired:
                    continue
                status = "succeeded" if exit_code == 0 else "failed"
                break
            for event, _ in selector.select(timer):
                name = event.data
                available = limits[name] - len(buffers[name])
                chunk = os.read(event.fd, min(65_536, available + 1))
                if not chunk:
                    selector.unregister(event.fileobj)
                else:
                    buffers[name].extend(chunk[:available])
                    if len(chunk) > available:
                        truncated.add(name)
        if truncated:
            status = "output_limit"
    return status, bytes(buffers["stdout"]), bytes(buffers["stderr"]), truncated


def _unavailable(
    *, status: ProcessStatus = "unknown", error_code: ErrorCode = "backend_unknown", elapsed_seconds: float | None = None,
    holds_capacity: bool = False,
) -> BashBackendOutcome:
    return BashBackendOutcome(
        execution=BashExecutionFact(status=status, output_available=False, error_code=error_code,
                                    elapsed_seconds=elapsed_seconds),
        stdout=b"", stderr=b"", holds_capacity=holds_capacity,
    )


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
