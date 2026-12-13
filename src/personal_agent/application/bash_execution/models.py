"""Immutable Bash requests, frozen execution identity and actual results."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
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

from personal_agent.application.workspace.sandbox import (
    EffectiveSandboxPolicy,
    TaskWorkspaceAccess,
    WorkspaceBinding,
)
from personal_agent.kernel.contracts.background import (
    CompletionNotice,
    DeferredWorkRef,
    ParentTaskBinding,
)
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
    TurnId,
)
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS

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
    "sandbox_unavailable",
    "sandbox_busy",
    "sandbox_policy_changed",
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


class BashBackgroundShellArgs(BashShellArgs):
    run_in_background: bool = Field(default=False, description=DEFAULT_PROMPTS.get(
        "bash_execution.parameter.run_in_background").template)


class BashArgs(BashBackgroundShellArgs):
    @model_serializer(mode="wrap")
    def serialize_background(self, handler):
        value = handler(self)
        if not self.run_in_background:
            value.pop("run_in_background")
        return value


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


class BashExecutionProfile(BashModel):
    authorized_principal: AuthenticatedPrincipal
    deployment_digest: Digest
    limits: BashExecutionLimits
    workspace_binding: WorkspaceBinding | None = None
    persistent_bash: bool = False
    allow_background: bool = False
    allow_network: bool = True
    hidden_directories: tuple[Path, ...] = ()

    @property
    def workspace(self):
        return self.workspace_binding.directory if self.workspace_binding is not None else None

    @property
    def task_workspace(self) -> bool:
        return self.workspace_binding is not None and self.workspace_binding.task_workspace


class BashExecutionSettings(BashModel):
    """Process resources and budgets for a named workspace binding."""

    binding_id: Identifier
    turn_timeout_seconds: PositiveSeconds = 3600
    max_total_tokens: PositiveInteger
    max_execution_seconds: PositiveSeconds
    limits: BashExecutionLimits = Field(default_factory=BashExecutionLimits)
    persistent_bash: bool = False
    allow_background: bool = False
    allow_network: bool = True
    hidden_directories: tuple[Path, ...] = ()

    @model_validator(mode="after")
    def validate_hidden_directories(self) -> BashExecutionSettings:
        if any(not path.is_absolute() or path.parent == path for path in self.hidden_directories):
            raise ValueError("Hidden Bash directories must be absolute non-root paths")
        return self


class BashExecutionAuthorization(BashExecutionSettings):
    """The deployed process limits bound to the canonical workspace scope."""

    binding: WorkspaceBinding

    @model_validator(mode="after")
    def validate_workspace_modes(self) -> BashExecutionAuthorization:
        if self.binding.id != self.binding_id:
            raise ValueError("Bash must reference the exact workspace binding")
        if self.binding.directory is not None and self.binding.task_workspace:
            raise ValueError("Task workspaces require the standalone Bash profile")
        if self.persistent_bash and not self.binding.task_workspace:
            raise ValueError("Persistent Bash requires an authorized task workspace")
        if self.allow_background and (self.binding.directory is not None or self.binding.task_workspace):
            raise ValueError("Background Bash requires an isolated workspace per command")
        return self

    @property
    def authorized_principal(self) -> AuthenticatedPrincipal:
        return self.binding.principal

    @property
    def conversation_id(self) -> str:
        return self.binding.session_id

    @property
    def retain_task_workspace(self) -> bool:
        return self.binding.task_workspace

    @property
    def workspace(self):
        return self.binding.directory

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
            workspace_binding=self.binding,
            persistent_bash=self.persistent_bash,
            allow_background=self.allow_background,
            allow_network=self.allow_network,
            hidden_directories=self.hidden_directories,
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


class _Executable(BashModel):
    execution_scope: ExecutionScope
    deployment_digest: Digest
    sandbox_policy: EffectiveSandboxPolicy
    limits: BashExecutionLimits
    program: BashInputIdentity
    inputs: tuple[BashInputIdentity, ...]
    workdir: str
    deadline_at: AwareDatetime
    command_digest: Digest
    task_workspace: TaskWorkspaceAccess | None = None

    @model_validator(mode="after")
    def validate_inputs(self, info: ValidationInfo) -> _Executable:
        prompts = info.context if isinstance(info.context, PromptCatalog) else DEFAULT_PROMPTS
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
        return self


class BashExecSpec(_Executable):
    """The process boundary has no access to job ancestry, admission or quota decisions."""

    background: bool


class BashExecutionCommand(_Executable):
    action_id: Identifier
    request_digest: Digest
    accepted_at: AwareDatetime
    reserved_seconds: PositiveSeconds
    background_parent: ParentTaskBinding | None = None

    def execution_spec(self) -> BashExecSpec:
        return BashExecSpec(
            execution_scope=self.execution_scope, deployment_digest=self.deployment_digest,
            sandbox_policy=self.sandbox_policy, limits=self.limits, program=self.program, inputs=self.inputs,
            workdir=self.workdir, deadline_at=self.deadline_at, command_digest=self.command_digest,
            task_workspace=self.task_workspace, background=self.background_parent is not None,
        )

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
        if self.background_parent is not None and (
            self.background_parent.principal != self.execution_scope.principal
            or self.background_parent.session_id != self.execution_scope.session_id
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
    sandbox_policy: EffectiveSandboxPolicy
    workspace_files: tuple[BashWorkspaceFile, ...]
    run_deadline_at: AwareDatetime
    remaining_execution_seconds: Seconds
    command: BashExecutionCommand | None = None
    execution: BashExecutionFact | None = None
    receipt: BashExecutionReceipt | None = None
    task_workspace: TaskWorkspaceAccess | None = None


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
