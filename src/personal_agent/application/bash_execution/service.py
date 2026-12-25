"""Freeze model-selected bytes, dispatch once, and publish actual process output."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool_runtime import accepted_tool_request_digest

from .models import (
    BASH_STREAM_PREVIEW_BYTES,
    PROGRAM_MAX_BYTES,
    BashArgs,
    BashBackendOutcome,
    BashExecutionCommand,
    BashExecutionFact,
    BashExecutionProfile,
    BashExecutionReceipt,
    BashInputIdentity,
    BashInputManifest,
    BashJobAccepted,
    BashJobSource,
    BashJournalView,
    BashToolResult,
)
from .ports import (
    BashArtifactPort,
    BashExecutionPort,
    BashJobSubmission,
    BashJournalPort,
)

BASH_EXECUTION_BACKGROUND_UNAVAILABLE_TEXT = 'The current execution configuration does not support background Bash.'

BASH_EXECUTION_ACCEPTED_DEPLOYMENT_TEXT = 'This run did not accept the Bash request under the current deployment.'

BASH_EXECUTION_SANDBOX_UNAVAILABLE_TEXT = 'The required Linux sandbox is unavailable. The Bash program did not start.'

BASH_EXECUTION_INPUT_BUDGET_EXHAUSTED_TEXT = 'This run reached its deadline or exhausted its allowance while preparing Bash inputs.'

BASH_EXECUTION_STDOUT_LIMIT_TEXT = 'stdout reached the capture limit; the original contains only the bytes actually captured.'

BASH_EXECUTION_STDERR_LIMIT_TEXT = 'stderr reached the capture limit; the original contains only the bytes actually captured.'

BASH_EXECUTION_OUTPUT_UNAVAILABLE_TEXT = (
    'The original job output cannot be recovered. The program was not rerun; do not interpret '
    'this as empty output.'
)

BASH_EXECUTION_INVALID_UTF8_TEXT = (
    '{stream} contains invalid UTF-8; captured original bytes are preserved and no text preview '
    'is provided.'
)

BASH_EXECUTION_TASK_WORKSPACE_UNAVAILABLE_TEXT = (
    "This command could not use the task's sandbox workspace and did not run. Resume the "
    'original task or create a workspace in a new authorized conversation.'
)

BASH_EXECUTION_SANDBOX_BUSY_TEXT = 'A sandbox operation is still running. Bash did not start. Submit a new request once it finishes.'

BASH_EXECUTION_SANDBOX_POLICY_CHANGED_TEXT = (
    'The sandbox permissions changed. Bash did not start. Submit a new request under the current '
    'permissions.'
)


class BashExecutionService:
    def __init__(
        self,
        *,
        artifacts: BashArtifactPort,
        journal: BashJournalPort,
        execution: BashExecutionPort,
        profile: BashExecutionProfile,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self.artifacts = artifacts
        self.journal = journal
        self.execution = execution
        self.profile = profile
        self.clock = clock

    def execute(
        self,
        arguments: BashArgs,
        *,
        execution_scope: ExecutionScope,
        action_id: str,
        request_digest: str,
        jobs: BashJobSubmission | None,
    ) -> BashToolResult | BashJobAccepted:
        if execution_scope.principal != self.profile.authorized_principal:
            raise PermissionError('The current principal is not authorized for this Bash execution deployment.')
        expected = accepted_tool_request_digest(
            execution_scope=execution_scope,
            action_id=action_id,
            tool_name="bash",
            arguments=arguments,
        )
        if request_digest != expected:
            raise PermissionError('The Bash request differs from its accepted digest.')
        if arguments.run_in_background and (jobs is None or not self.profile.allow_background):
            raise PermissionError(BASH_EXECUTION_BACKGROUND_UNAVAILABLE_TEXT)
        view = self.journal.load_bash_execution(
            execution_scope=execution_scope,
            action_id=action_id,
            request_digest=request_digest,
            retain_task_workspace=self.profile.task_workspace,
        )
        if (
            view.execution_scope != execution_scope
            or view.action_id != action_id
            or view.arguments != arguments
            or view.request_digest != request_digest
            or view.deployment_digest != self.profile.deployment_digest
        ):
            raise PermissionError(BASH_EXECUTION_ACCEPTED_DEPLOYMENT_TEXT)
        if view.command is not None:
            self._validate_command(view.command, view)
        if view.receipt is not None and view.receipt.status != "unknown":
            if view.command is None:
                raise ValueError('The Bash receipt is missing its frozen Command.')
            return self._response(view.receipt, execution_scope)
        if view.execution is None and not self.execution.available:
            raise PermissionError(BASH_EXECUTION_SANDBOX_UNAVAILABLE_TEXT)
        command = view.command
        if command is None:
            if view.execution is not None or view.receipt is not None:
                raise ValueError('The Bash execution record is missing its frozen Command.')
            parent = jobs.parent_for(execution_scope) if arguments.run_in_background and jobs is not None else None
            deadline = jobs.deadline_for(parent) if parent is not None and jobs is not None else view.run_deadline_at
            command = self._command(view, background_parent=parent, deadline=deadline)
            self.journal.bind_bash_command(
                execution_scope=execution_scope,
                action_id=action_id,
                command=command,
            )
        if command.background_parent is not None:
            if jobs is None:
                raise PermissionError(BASH_EXECUTION_BACKGROUND_UNAVAILABLE_TEXT)
            return jobs.register(command)
        if view.command is not None and view.execution is None:
            self._validate_input_identities(command)
        if view.execution is not None:
            # Dispatching and terminal-without-receipt both resume the original
            # job. A missing capture must never trigger another computation.
            outcome = self.execution.reconcile(command.execution_spec())
            if view.execution.status not in {"dispatching", "unknown"}:
                original = view.execution
                if outcome.execution.output_available:
                    if outcome.execution != original:
                        raise ValueError('The recovered Bash result differs from the saved process facts.')
                else:
                    # Reconciliation may lose a capture, but cannot erase an
                    # already committed exit code, OOM fact or actual runtime.
                    outcome = outcome.model_copy(
                        update={
                            "execution": original.model_copy(
                                update={"output_available": False}
                            )
                        }
                    )
        else:
            self.journal.record_bash_execution(
                execution_scope=execution_scope,
                action_id=action_id,
                fact=BashExecutionFact(status="dispatching", output_available=False),
            )
            outcome = self.execution.execute(
                command.execution_spec(), lambda item: self.locate_input(item, execution_scope), run_deadline_at=view.run_deadline_at,
            )
        if view.execution is None or view.execution.status in {
            "dispatching",
            "unknown",
        }:
            self.journal.record_bash_execution(
                execution_scope=execution_scope,
                action_id=action_id,
                fact=outcome.execution,
            )
        receipt = self.publish_outcome(command, outcome)
        self.journal.record_bash_result(
            execution_scope=execution_scope,
            action_id=action_id,
            receipt=receipt,
        )
        return self._response(receipt, execution_scope, stdout=outcome.stdout, stderr=outcome.stderr)

    def load_background_command(self, source: BashJobSource) -> BashExecutionCommand:
        view = self.journal.load_bash_execution(
            execution_scope=source.execution_scope, action_id=source.action_id,
            request_digest=source.request_digest,
        )
        command = view.command
        if (command is None or command.background_parent is None or BashJobSource.from_command(command) != source
                or command.deployment_digest != self.profile.deployment_digest):
            raise PermissionError(BASH_EXECUTION_ACCEPTED_DEPLOYMENT_TEXT)
        self._validate_command(command, view)
        return command

    def _input_identity(
        self, name: str, ref: ResourceRef, scope: ExecutionScope, *, max_bytes: int | None = None
    ) -> BashInputIdentity:
        if ref.resource_type != "artifact" or ref.owner != scope.principal:
            raise PermissionError('Bash can read only exact Artifacts owned by the current principal.')
        metadata = self.artifacts.describe_upload(
            ref,
            principal=scope.principal,
            owner=scope.principal,
        )
        if metadata.resource_ref != ref or (max_bytes is not None and metadata.size_bytes > max_bytes):
            raise ValueError('The Bash input identity or byte length exceeds the boundary.')
        return BashInputIdentity.model_validate({
            "name": name, "resource_ref": ref,
            "content_digest": metadata.content_digest, "size_bytes": metadata.size_bytes,
        })

    def locate_input(self, identity: BashInputIdentity, scope: ExecutionScope) -> Path:
        stored, path = self.artifacts.locate_upload(
            identity.resource_ref,
            principal=scope.principal,
            owner=scope.principal,
        )
        if (stored.resource_ref != identity.resource_ref or stored.size_bytes != identity.size_bytes
                or stored.content_digest != identity.content_digest):
            raise ValueError('The Artifact identity changed while Bash input was being read.')
        return path

    def _publish(
        self,
        scope: ExecutionScope,
        key: str,
        name: str,
        content: bytes,
        *,
        mime: str,
        sources: tuple[ResourceRef, ...] = (),
        limitations: tuple[str, ...] = (),
    ) -> ResourceRef:
        return self.artifacts.publish_machine(
            execution_scope=scope,
            producer_key=f"python-execution:{key}:{name}:{hashlib.sha256(content).hexdigest()}",
            producer_ref=key,
            filename=name,
            content_type=mime,
            file_bytes=content,
            kind="bash_execution",
            source_artifact_refs=tuple(dict.fromkeys(sources)),
            limitations=limitations,
        )

    def _command(
        self, view: BashJournalView, *, background_parent: ParentTaskBinding | None, deadline: datetime,
    ) -> BashExecutionCommand:
        run_deadline = min(view.run_deadline_at, deadline)
        if (
            view.remaining_execution_seconds <= 0
            or self.clock() >= run_deadline
        ):
            raise TimeoutError('This run has exhausted its execution allowance or absolute deadline.')
        scope = view.execution_scope
        content = view.arguments.command.encode("utf-8")
        program_ref = self._publish(
            scope,
            view.request_digest,
            "command.sh",
            content,
            mime="text/x-shellscript",
        )
        source = self._input_identity(
            "command.sh", program_ref, scope, max_bytes=PROGRAM_MAX_BYTES
        )
        inputs = tuple(self._input_identity(file.name, file.resource_ref, scope) for file in view.workspace_files)
        now = self.clock()
        reserved = min(
            self.profile.limits.timeout_seconds,
            view.remaining_execution_seconds,
            (run_deadline - now).total_seconds(),
        )
        if reserved <= 0:
            raise TimeoutError(BASH_EXECUTION_INPUT_BUDGET_EXHAUSTED_TEXT)
        deadline = min(
            run_deadline,
            now + timedelta(microseconds=int(reserved * 1_000_000)),
        )
        reserved = (deadline - now).total_seconds()
        if reserved <= 0:
            raise TimeoutError('The remaining Bash allowance is below execution timer resolution.')
        limits = self.profile.limits.model_copy(update={"timeout_seconds": reserved})
        fields = dict(
            execution_scope=scope,
            action_id=view.action_id,
            request_digest=view.request_digest,
            deployment_digest=view.deployment_digest,
            sandbox_policy=view.sandbox_policy,
            limits=limits,
            program=source,
            inputs=inputs,
            workdir=view.arguments.workdir,
            accepted_at=now,
            deadline_at=deadline,
            reserved_seconds=reserved,
            task_workspace=view.task_workspace,
            background_parent=background_parent,
        )
        # Reparse the full payload so the digest uses exactly the persisted JSON
        # representation (including aware datetime and float serialization).
        provisional = BashExecutionCommand.model_construct(
            **fields, command_digest="0" * 64
        )
        return BashExecutionCommand.model_validate(
            {**fields, "command_digest": provisional.bound_digest()},
        )

    def _validate_command(
        self, command: BashExecutionCommand, view: BashJournalView
    ) -> None:
        if (
            command.execution_scope != view.execution_scope
            or command.action_id != view.action_id
            or command.request_digest != view.request_digest
            or command.deployment_digest != view.deployment_digest
            or command.sandbox_policy != view.sandbox_policy
            or command.deadline_at > view.run_deadline_at
            or command.limits.model_dump(exclude={"timeout_seconds"})
            != self.profile.limits.model_dump(exclude={"timeout_seconds"})
            or command.limits.timeout_seconds > self.profile.limits.timeout_seconds
            or command.workdir != view.arguments.workdir
            or command.task_workspace != view.task_workspace
            or (command.background_parent is not None) != view.arguments.run_in_background
        ):
            raise PermissionError('The frozen Bash Command differs from the accepted request or deployment.')
        expected = view.arguments.command.encode("utf-8")
        if command.program.content_digest != hashlib.sha256(
            expected
        ).hexdigest() or command.program.size_bytes != len(expected):
            raise ValueError('The frozen Bash program differs from the accepted original bytes.')

    def _validate_input_identities(self, command: BashExecutionCommand) -> None:
        for item in (command.program, *command.inputs):
            current = self._input_identity(
                item.name, item.resource_ref, command.execution_scope, max_bytes=item.size_bytes,
            )
            if current != item:
                raise ValueError('The original Bash artifact differs from the frozen Command.')

    def publish_outcome(
        self, command: BashExecutionCommand, outcome: BashBackendOutcome
    ) -> BashExecutionReceipt:
        fact = outcome.execution
        if fact.status == "dispatching":
            raise ValueError('The executor cannot return dispatching as an execution result.')
        if (
            len(outcome.stdout) > command.limits.stdout_bytes
            or len(outcome.stderr) > command.limits.stderr_bytes
        ):
            raise ValueError('The executor returned more bytes than the frozen capture allowance.')
        sources = (
            command.program.resource_ref,
            *(item.resource_ref for item in command.inputs),
        )
        manifest = BashInputManifest(
            command_digest=command.command_digest,
            program=command.program,
            inputs=command.inputs,
            limits=command.limits,
        )
        manifest_ref = self._publish(
            command.execution_scope,
            command.command_digest,
            "input_manifest.json",
            (manifest.model_dump_json() + "\n").encode("utf-8"),
            mime="application/json",
            sources=sources,
        )
        limitations = []
        status = fact.status
        error = fact.error_code
        if fact.stdout_truncated:
            limitations.append(BASH_EXECUTION_STDOUT_LIMIT_TEXT)
        if fact.stderr_truncated:
            limitations.append(BASH_EXECUTION_STDERR_LIMIT_TEXT)
        stdout_ref = stderr_ref = None
        if fact.output_available:
            for stream, content in (
                ("stdout", outcome.stdout),
                ("stderr", outcome.stderr),
            ):
                try:
                    content.decode("utf-8", errors="strict")
                    mime = "text/plain"
                except UnicodeDecodeError:
                    mime = "application/octet-stream"
                    limitations.append(
                        BASH_EXECUTION_INVALID_UTF8_TEXT.format(stream=stream)
                    )
                    if stream == "stdout" and status == "succeeded":
                        status, error = "invalid_output", "invalid_output"
                ref = self._publish(
                    command.execution_scope,
                    command.command_digest,
                    f"{stream}.{'txt' if mime == 'text/plain' else 'bin'}",
                    content,
                    mime=mime,
                    sources=(*sources, manifest_ref),
                    limitations=tuple(limitations),
                )
                if stream == "stdout":
                    stdout_ref = ref
                else:
                    stderr_ref = ref
        elif fact.elapsed_seconds != 0 or status not in {"cancelled", "timed_out"}:
            limitation = {
                "workspace_unavailable": BASH_EXECUTION_TASK_WORKSPACE_UNAVAILABLE_TEXT,
                "sandbox_unavailable": BASH_EXECUTION_SANDBOX_UNAVAILABLE_TEXT,
                "sandbox_busy": BASH_EXECUTION_SANDBOX_BUSY_TEXT,
                "sandbox_policy_changed": BASH_EXECUTION_SANDBOX_POLICY_CHANGED_TEXT,
            }.get(error, BASH_EXECUTION_OUTPUT_UNAVAILABLE_TEXT)
            limitations.append(limitation)
            if status == "succeeded":
                status, error = "failed", "output_unavailable"
        return BashExecutionReceipt(
            action_id=command.action_id,
            command_digest=command.command_digest,
            status=status,
            program_ref=command.program.resource_ref,
            input_manifest_ref=manifest_ref,
            stdout_ref=stdout_ref,
            stderr_ref=stderr_ref,
            process_exit_code=fact.process_exit_code,
            elapsed_seconds=fact.elapsed_seconds,
            stdout_truncated=fact.stdout_truncated,
            stderr_truncated=fact.stderr_truncated,
            error_code=error,
            limits=command.limits,
            limitations=tuple(limitations),
        )

    def _response(
        self, receipt: BashExecutionReceipt, scope: ExecutionScope,
        *, stdout: bytes | None = None, stderr: bytes | None = None,
    ) -> BashToolResult:
        previews: dict[str, str | int | None] = {}
        for stream, ref, content in (
            ("stdout", receipt.stdout_ref, stdout),
            ("stderr", receipt.stderr_ref, stderr),
        ):
            preview = omitted = None
            if ref is not None:
                if content is None:
                    # A settled receipt can be replayed without dispatching the command again.
                    _, content = self.artifacts.read_upload(ref, principal=scope.principal, owner=scope.principal)
                try:
                    text = content.decode("utf-8", errors="strict")
                except UnicodeDecodeError:
                    pass
                else:
                    preview = text
                    if len(content) > BASH_STREAM_PREVIEW_BYTES:
                        # The full stream is valid UTF-8. Only its first retained code point can be partial.
                        preview = content[-BASH_STREAM_PREVIEW_BYTES:].decode("utf-8", errors="ignore")
                    omitted = len(text) - len(preview)
            previews[f"{stream}_preview"] = preview
            previews[f"{stream}_omitted_chars"] = omitted
        return BashToolResult(
            receipt=receipt, limitations=receipt.limitations, **previews
        )
