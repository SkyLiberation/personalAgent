from __future__ import annotations

from typing import Literal

from pydantic import model_validator

from personal_agent.application.workspace.files import (
    WorkspaceMutationArguments,
    WorkspaceMutationCommand,
    WorkspaceWriteResult,
    WriteFileArguments,
    WorkspaceMutationReceipt,
)
from personal_agent.application.workspace.sandbox import EffectiveSandboxPolicy

from ..errors import ConversationOperationConflict
from ..tool_observation import ActionObservation
from .base import Admission, Cancelled


class AcceptedWorkspaceMutation(Admission):
    tool_name: Literal["workspace_edit", "write"]
    arguments: WorkspaceMutationArguments
    sandbox_policy: EffectiveSandboxPolicy
    command: WorkspaceMutationCommand | None = None
    receipt: WorkspaceMutationReceipt | None = None
    failure: ActionObservation | None = None

    @property
    def bound_policy(self) -> EffectiveSandboxPolicy:
        return self.sandbox_policy

    def require_successor(self, current: Admission) -> None:
        if (not isinstance(current, AcceptedWorkspaceMutation)
                or self.command is not None and current.command != self.command
                or self.receipt is not None and current.receipt != self.receipt
                or self.failure is not None and current.failure != self.failure):
            raise ConversationOperationConflict("工作区写入的命令和回执不可改写。")

    @model_validator(mode="after")
    def validate_workspace_mutation(self) -> "AcceptedWorkspaceMutation":
        write = isinstance(self.arguments, WriteFileArguments)
        if write != (self.tool_name == "write"):
            raise ValueError("Workspace operation does not match its arguments")
        command = self.command
        if command is not None and (
            self.failure is not None or command.scope != self.execution_scope
            or command.request_digest != self.request_digest or command.policy != self.sandbox_policy
            or command.arguments != self.arguments
        ):
            raise ValueError("workspace mutation command does not match the admitted request")
        if self.receipt is not None and (command is None or self.receipt.command_digest != command.digest):
            raise ValueError("workspace mutation receipt does not match its command")
        if self.receipt is not None and (result := self.receipt.result) is not None:
            if result.file_path != self.arguments.file_path or write != isinstance(result, WorkspaceWriteResult):
                raise ValueError("Workspace result does not match its operation")
            if isinstance(result, WorkspaceWriteResult) and command is not None:
                if (result.operation == "create") != (command.expected_version is None):
                    raise ValueError("Workspace result does not match its write intent")
        return self

    @property
    def retain_history(self) -> bool:
        return self.receipt is None and self.failure is None

    @property
    def can_read_existing(self) -> bool:
        return self.command is not None or self.failure is not None

    def unsettled(self, cancelled: Cancelled) -> bool:
        return self.command is not None and self.receipt is None
