"""Immutable Bash requests, frozen execution identity and actual results."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_serializer,
    model_validator,
)

from personal_agent.kernel.contracts.background import CompletionNotice, DeferredWorkRef, ParentTaskBinding
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, TurnId
from personal_agent.kernel.prompts import DEFAULT_PROMPTS
from personal_agent.kernel.prompt_registry import PromptCatalog

PROGRAM_MAX_BYTES = 128 * 1024
BASH_STREAM_PREVIEW_BYTES = 64_000
BASH_JOB_LIST_DEFAULT_LIMIT = 20
BASH_JOB_LIST_MAX_LIMIT = 50
BASH_DEFAULT_INPUTS_DIR = "/workspace"
BASH_SHARED_INPUTS_DIR = "/workspace/inputs"
BASH_TEMP_DIR = "/tmp"
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Identifier = Annotated[str, Field(min_length=1)]
Seconds = Annotated[float, Field(ge=0, allow_inf_nan=False)]
PositiveSeconds = Annotated[float, Field(gt=0, allow_inf_nan=False)]
PositiveInteger = Annotated[int, Field(strict=True, gt=0)]
ProcessStatus = Literal[
    "dispatching", "succeeded", "failed", "timed_out", "output_limit", "cancelled", "unknown"
]
ResultStatus = Literal[
    "succeeded", "failed", "timed_out", "output_limit", "cancelled", "unknown", "invalid_output"
]
BashJobOperation = Literal["list", "output", "kill"]
BashJobLifecycle = ResultStatus | Literal["queued", "dispatching", "running", "stopping"]
BashJobAdmission = Literal["pending", "accepted", "rejected"]
ErrorCode = Literal[
    "execution_failed",
    "deadline",
    "output_limit",
    "backend_unknown",
    "invalid_output",
    "output_unavailable",
    "workspace_unavailable",
    "cancelled",
]
_FILENAME = re.compile(r"[A-Za-z0-9_.-]{1,64}\Z")
_DEVICES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"{prefix}{number}" for prefix in ("com", "lpt") for number in range(1, 10)}
)
_RESERVED = frozenset({"program.py", "input_manifest.json"})


class BashModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, validate_default=True)


def canonical_digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()


def validate_execution_filename(name: str, *, allow_reserved: bool = False, prompts: PromptCatalog = DEFAULT_PROMPTS) -> str:
    if (
        not _FILENAME.fullmatch(name)
        or name in {".", ".."}
        or name.endswith(".")
        or name.split(".", 1)[0].casefold() in _DEVICES
        or (not allow_reserved and name.casefold() in _RESERVED)
    ):
        raise ValueError(prompts.render('bash_validation.filename'))
    return name


def validate_workspace_path(value: str, *, prompts: PromptCatalog = DEFAULT_PROMPTS) -> str:
    for part in value.split("/"):
        if (not part or part in {".", ".."} or len(part.encode("utf-8")) > 160
                or re.search(r'[\x00-\x1f<>:"\\|?*]', part) or part.endswith((".", " "))
                or part.split(".", 1)[0].casefold() in _DEVICES):
            raise ValueError(prompts.render("bash_validation.filename"))
    return value


class BashShellArgs(BashModel):
    command: str = Field(description=DEFAULT_PROMPTS.get("bash_execution.parameter.command").template)
    description: str = Field(min_length=1, max_length=512,
                             description=DEFAULT_PROMPTS.get("bash_execution.parameter.description").template)
    workdir: str = Field(default=".", max_length=256,
                         description=DEFAULT_PROMPTS.get("bash_execution.parameter.workdir").template)

    @field_validator("command")
    @classmethod
    def bounded_command(cls, command: str, info: ValidationInfo) -> str:
        prompts = info.context if isinstance(info.context, PromptCatalog) else DEFAULT_PROMPTS
        if not command.strip() or "\x00" in command or len(command.encode("utf-8")) > PROGRAM_MAX_BYTES:
            raise ValueError(prompts.render("bash_validation.program_size"))
        return command

    @field_validator("workdir")
    @classmethod
    def relative_workdir(cls, workdir: str, info: ValidationInfo) -> str:
        if workdir == ".":
            return workdir
        prompts = info.context if isinstance(info.context, PromptCatalog) else DEFAULT_PROMPTS
        return validate_workspace_path(workdir, prompts=prompts)


class BashWorkspaceFileAction(BashModel):
    operation: Literal["read", "edit"]
    file_path: str = Field(pattern=rf"^{BASH_TEMP_DIR}/[^\x00-\x1f]+$", max_length=4096)


class BashForegroundArgs(BashShellArgs):
    model_config = ConfigDict(title="BashArgs")

    workspace_file: BashWorkspaceFileAction | None = None

    @model_serializer(mode="wrap")
    def serialize_workspace_file(self, handler):
        value = handler(self)
        if self.workspace_file is None:
            value.pop("workspace_file", None)
        if value.get("run_in_background") is False:
            value.pop("run_in_background")
        return value


class BashBackgroundShellArgs(BashShellArgs):
    run_in_background: bool = Field(default=False, description=DEFAULT_PROMPTS.get(
        "bash_execution.parameter.run_in_background").template)


class BashArgs(BashForegroundArgs, BashBackgroundShellArgs):
    pass


class BashWorkspaceFile(BashModel):
    name: str
    resource_ref: ResourceRef


BashInputScope = Literal["history", "task", "attachments"]


class BashExecutionLimits(BashModel):
    timeout_seconds: PositiveSeconds = 60
    stdout_bytes: Annotated[int, Field(strict=True, gt=0, le=16 * 1024 * 1024)] = (
        16 * 1024 * 1024
    )
    stderr_bytes: Annotated[int, Field(strict=True, gt=0, le=64 * 1024)] = 64 * 1024


class BashWorkspaceBinding(BashModel):
    """Writable native directory expressly shared with the named MCP server."""

    mcp_server_id: Identifier
    host_path: Path
    root: str = Field(pattern=r"^/workspace/(?:[A-Za-z0-9_-]+/)+[A-Za-z0-9_-]+$")

    @field_validator("host_path")
    @classmethod
    def absolute_host_path(cls, path: Path) -> Path:
        if not path.is_absolute():
            raise ValueError("The Bash workspace host path must be absolute")
        return path


class BashTaskWorkspacePolicy(BashModel):
    conversation_id: Identifier


class BashTaskWorkspaceAccess(BashModel):
    task_id: Identifier
    predecessor_turn_ids: tuple[Identifier, ...]


class BashExecutionProfile(BashModel):
    authorized_principal: AuthenticatedPrincipal
    deployment_digest: Digest
    limits: BashExecutionLimits
    workspace: BashWorkspaceBinding | None = None
    task_workspace: BashTaskWorkspacePolicy | None = None
    persistent_bash: bool = False
    allow_background: bool = False
    allow_network: bool = True
    hidden_directories: tuple[Path, ...] = ()


class BashExecutionAuthorization(BashModel):
    """Operator-owned permit for one analysis conversation."""

    authorized_principal: AuthenticatedPrincipal
    conversation_id: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9._:-]+$")
    turn_timeout_seconds: PositiveSeconds = 3600
    max_total_tokens: PositiveInteger
    max_execution_seconds: PositiveSeconds
    limits: BashExecutionLimits = Field(default_factory=BashExecutionLimits)
    workspace: BashWorkspaceBinding | None = None
    retain_task_workspace: Literal[True] | None = None
    persistent_bash: Literal[True] | None = None
    allow_background: Literal[True] | None = None
    allow_network: bool = True
    hidden_directories: tuple[Path, ...] = ()

    @model_validator(mode="after")
    def validate_workspace_modes(self) -> BashExecutionAuthorization:
        if self.workspace is not None and self.retain_task_workspace:
            raise ValueError("Task workspaces require the standalone Bash profile")
        if self.persistent_bash and not self.retain_task_workspace:
            raise ValueError("Persistent Bash requires an authorized task workspace")
        if self.allow_background and (self.workspace is not None or self.retain_task_workspace):
            raise ValueError("Background Bash requires an isolated workspace per command")
        if any(not path.is_absolute() or path.parent == path for path in self.hidden_directories):
            raise ValueError("Hidden Bash directories must be absolute non-root paths")
        return self

    @property
    def authorization_digest(self) -> Digest:
        payload = self.model_dump(mode="json", exclude_none=True)
        if self.retain_task_workspace:
            # A retained workspace must match the directory bound by its permit.
            payload["task_workspace_root"] = BASH_TEMP_DIR
        return canonical_digest(payload)

    def execution_profile(self) -> BashExecutionProfile:
        return BashExecutionProfile(
            authorized_principal=self.authorized_principal,
            deployment_digest=self.authorization_digest,
            limits=self.limits,
            workspace=self.workspace,
            persistent_bash=self.persistent_bash is True,
            allow_background=self.allow_background is True,
            allow_network=self.allow_network,
            hidden_directories=self.hidden_directories,
            task_workspace=BashTaskWorkspacePolicy(
                conversation_id=self.conversation_id,
            ) if self.retain_task_workspace else None,
        )


class BashInputIdentity(BashModel):
    name: str
    resource_ref: ResourceRef
    content_digest: Digest
    size_bytes: Annotated[int, Field(strict=True, ge=0)]

    @field_validator("name")
    @classmethod
    def safe_name(cls, name: str, info: ValidationInfo) -> str:
        prompts = info.context if isinstance(info.context, PromptCatalog) else DEFAULT_PROMPTS
        return validate_workspace_path(name, prompts=prompts)


class BashExecutionCommand(BashModel):
    execution_scope: ExecutionScope
    action_id: Identifier
    request_digest: Digest
    deployment_digest: Digest
    limits: BashExecutionLimits
    program: BashInputIdentity
    inputs: tuple[BashInputIdentity, ...]
    workdir: str
    accepted_at: AwareDatetime
    deadline_at: AwareDatetime
    reserved_seconds: PositiveSeconds
    command_digest: Digest
    task_workspace: BashTaskWorkspaceAccess | None = None
    workspace_file: BashWorkspaceFileAction | None = None
    background_parent: ParentTaskBinding | None = None

    @model_serializer(mode="wrap")
    def serialize_workspace_file(self, handler):
        value = handler(self)
        if self.workspace_file is None:
            value.pop("workspace_file", None)
        return value

    def bound_digest(self) -> str:
        payload = self.model_dump(mode="json", exclude={"command_digest"})
        if self.task_workspace is None:
            payload.pop("task_workspace")
        if self.background_parent is None:
            payload.pop("background_parent")
        return canonical_digest(payload)

    @model_validator(mode="after")
    def validate_command(self, info: ValidationInfo) -> BashExecutionCommand:
        prompts = info.context if isinstance(info.context, PromptCatalog) else DEFAULT_PROMPTS
        if self.workspace_file is not None and self.task_workspace is None:
            raise ValueError("file operations require an authorized task workspace")
        if self.background_parent is not None and (
            self.background_parent.principal != self.execution_scope.principal
            or self.background_parent.session_id != self.execution_scope.session_id
            or self.workspace_file is not None
        ):
            raise ValueError("Bash background job is outside its authorized execution scope")
        if self.deadline_at <= self.accepted_at:
            raise ValueError(prompts.render('bash_validation.deadline'))
        if (
            self.reserved_seconds > self.limits.timeout_seconds
            or self.reserved_seconds
            > (self.deadline_at - self.accepted_at).total_seconds()
        ):
            raise ValueError(prompts.render('bash_validation.reservation'))
        if (
            self.program.name != "command.sh"
            or self.program.size_bytes > PROGRAM_MAX_BYTES
        ):
            raise ValueError(prompts.render('bash_validation.program_identity'))
        names = [item.name.casefold() for item in (self.program, *self.inputs)]
        if self.workdir != ".":
            validate_workspace_path(self.workdir, prompts=prompts)
        if len(names) != len(set(names)):
            raise ValueError(prompts.render('bash_validation.duplicate_inputs'))
        if any(
            item.resource_ref.owner != self.execution_scope.principal
            or item.resource_ref.resource_type != "artifact"
            for item in (self.program, *self.inputs)
        ):
            raise ValueError(prompts.render('bash_validation.input_owner'))
        if self.command_digest != self.bound_digest():
            raise ValueError(prompts.render('bash_validation.command_digest'))
        return self

    @property
    def job_ref(self) -> DeferredWorkRef:
        if self.background_parent is None:
            raise ValueError("Foreground Bash commands have no job reference")
        return DeferredWorkRef(kind="job", id=self.command_digest)


class BashExecutionFact(BashModel):
    status: ProcessStatus
    process_exit_code: int | None = None
    elapsed_seconds: Seconds | None = None
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    output_available: bool = True
    error_code: ErrorCode | None = None


class BashExecutionReceipt(BashModel):
    action_id: Identifier
    command_digest: Digest
    status: ResultStatus
    program_ref: ResourceRef
    input_manifest_ref: ResourceRef
    stdout_ref: ResourceRef | None = None
    stderr_ref: ResourceRef | None = None
    process_exit_code: int | None = None
    elapsed_seconds: Seconds | None = None
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    error_code: ErrorCode | None = None
    limits: BashExecutionLimits
    limitations: tuple[str, ...] = ()

    @property
    def notice_status(self) -> Literal["succeeded", "failed", "timed_out", "cancelled", "unknown"]:
        return "failed" if self.status in {"invalid_output", "output_limit"} else self.status


class BashJournalView(BashModel):
    execution_scope: ExecutionScope
    action_id: Identifier
    arguments: BashArgs
    request_digest: Digest
    deployment_digest: Digest
    workspace_files: tuple[BashWorkspaceFile, ...]
    run_deadline_at: AwareDatetime
    remaining_execution_seconds: Seconds
    command: BashExecutionCommand | None = None
    execution: BashExecutionFact | None = None
    receipt: BashExecutionReceipt | None = None
    task_workspace: BashTaskWorkspaceAccess | None = None


class BashBackendOutcome(BashModel):
    execution: BashExecutionFact
    stdout: bytes
    stderr: bytes
    holds_capacity: bool = False

    @model_validator(mode="after")
    def validate_capacity_evidence(self) -> BashBackendOutcome:
        if self.holds_capacity and self.execution.status != "unknown":
            raise ValueError("Only an unknown process outcome can retain execution capacity")
        return self


class BashJobSource(BashModel):
    """Locator for the original frozen Command in the accepted tool request."""

    execution_scope: ExecutionScope
    action_id: Identifier
    request_digest: Digest
    command_digest: Digest
    parent: ParentTaskBinding
    deadline_at: AwareDatetime

    @model_validator(mode="after")
    def validate_source(self) -> BashJobSource:
        if (self.execution_scope.turn_id is None or self.execution_scope.task_id != self.action_id
                or self.execution_scope.principal != self.parent.principal
                or self.execution_scope.session_id != self.parent.session_id):
            raise ValueError("Bash job must reference its original accepted action")
        return self

    @classmethod
    def from_command(cls, command: BashExecutionCommand) -> BashJobSource:
        if command.background_parent is None:
            raise ValueError("Bash job requires its original parent binding")
        return cls(execution_scope=command.execution_scope, action_id=command.action_id,
                   request_digest=command.request_digest, command_digest=command.command_digest,
                   parent=command.background_parent, deadline_at=command.deadline_at)

    @property
    def work(self) -> DeferredWorkRef:
        return DeferredWorkRef(kind="job", id=self.command_digest)

    @property
    def origin_turn_id(self) -> TurnId:
        if self.execution_scope.turn_id is None:
            raise ValueError("Bash job requires its originating turn")
        return self.execution_scope.turn_id


class BashJobState(BashModel):
    source: BashJobSource
    admission: BashJobAdmission = "pending"
    cancel_requested: bool = False
    dispatched: bool = False
    started: bool = False
    delivered_version: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_execution(self) -> BashJobState:
        if ((self.dispatched or self.cancel_requested or self.delivered_version) and self.admission != "accepted"
                or self.started and not self.dispatched):
            raise ValueError("Bash job has inconsistent execution state")
        return self


class BashJobCompletion(BashModel):
    receipt: BashExecutionReceipt
    notice: CompletionNotice

    @model_validator(mode="after")
    def validate_completion(self) -> BashJobCompletion:
        if (self.notice.work.kind != "job" or self.notice.work.id != self.receipt.command_digest
                or self.notice.status != self.receipt.notice_status):
            raise ValueError("Bash job notice is not bound to the settled outcome")
        return self


class BashJobRecord(BashJobState):
    sequence: int = Field(ge=1)
    latest: BashJobCompletion | None = None

    @model_validator(mode="after")
    def validate_latest(self) -> BashJobRecord:
        latest = self.latest
        if latest is not None and (self.admission != "accepted" or latest.notice.work != self.source.work
                                    or latest.notice.parent != self.source.parent
                                    or latest.receipt.action_id != self.source.action_id):
            raise ValueError("Bash job completion is outside its accepted source")
        if self.delivered_version > (latest.notice.version if latest is not None else 0):
            raise ValueError("Bash job delivery cursor exceeds its published results")
        return self

    @property
    def receipt(self) -> BashExecutionReceipt | None:
        return self.latest.receipt if self.latest is not None else None

    @property
    def status(self) -> BashJobLifecycle:
        if self.latest is not None:
            return self.latest.receipt.status
        if self.cancel_requested:
            return "stopping" if self.dispatched else "cancelled"
        if self.started:
            return "running"
        return "dispatching" if self.dispatched else "queued"


class BashJobAccepted(BashModel):
    status: Literal["accepted"] = "accepted"
    job_ref: DeferredWorkRef


class BashJobSummary(BashModel):
    job_ref: DeferredWorkRef
    origin_turn_id: TurnId
    status: BashJobLifecycle
    cancel_requested: bool
    result_version: int | None = Field(default=None, ge=1)
    holds_capacity: bool = False


class BashJobStatus(BashJobSummary):
    receipt: BashExecutionReceipt | None = None
    notice: CompletionNotice | None = None
    unavailable_outputs: tuple[Literal["stdout", "stderr"], ...] = ()


class BashJobPage(BashModel):
    jobs: tuple[BashJobSummary, ...] = ()
    next_cursor: int | None = Field(default=None, ge=1)


class BashInputManifest(BashModel):
    command_digest: Digest
    program: BashInputIdentity
    inputs: tuple[BashInputIdentity, ...]
    limits: BashExecutionLimits


class BashToolResult(BashModel):
    receipt: BashExecutionReceipt
    stdout_preview: str | None = None
    stderr_preview: str | None = None
    stdout_omitted_chars: int | None = Field(default=None, ge=0)
    stderr_omitted_chars: int | None = Field(default=None, ge=0)
    limitations: tuple[str, ...] = ()

    @field_validator("stdout_preview", "stderr_preview")
    @classmethod
    def validate_preview_size(cls, preview: str | None) -> str | None:
        if preview is not None and len(preview.encode("utf-8")) > BASH_STREAM_PREVIEW_BYTES:
            raise ValueError("Bash stream preview exceeds its UTF-8 byte limit")
        return preview

    def shell_output(self) -> str:
        parts = [self.stdout_preview] if self.stdout_preview else []
        if self.stdout_omitted_chars:
            parts.append("[stdout truncated]")
        if self.stderr_preview:
            parts.append(f"[stderr]\n{self.stderr_preview}")
        if self.stderr_omitted_chars:
            parts.append("[stderr truncated]")
        if self.receipt.error_code == "workspace_unavailable":
            parts.extend(self.limitations)
        if self.receipt.status not in {"failed", "succeeded"} or self.receipt.process_exit_code is None:
            parts.append(f"[{self.receipt.status}]")
        if self.receipt.process_exit_code is not None:
            parts.append(f"[exit code: {self.receipt.process_exit_code}]")
        return "\n".join(parts)
