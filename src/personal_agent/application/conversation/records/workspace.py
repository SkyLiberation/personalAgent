from __future__ import annotations

from typing import Literal

from pydantic import model_validator

from personal_agent.application.text_edit import LiteralTextEdit
from personal_agent.application.workspace.files import (
    WorkspaceEditCommand,
    WorkspaceEditReceipt,
)
from personal_agent.application.workspace.sandbox import EffectiveSandboxPolicy

from ..errors import ConversationOperationConflict
from ..tool_observation import ActionObservation
from .base import Admission, Cancelled


class AcceptedWorkspaceEditToolRequest(Admission):
    tool_name: Literal["workspace_edit"] = "workspace_edit"
    arguments: LiteralTextEdit
    sandbox_policy: EffectiveSandboxPolicy
    command: WorkspaceEditCommand | None = None
    receipt: WorkspaceEditReceipt | None = None
    failure: ActionObservation | None = None

    @property
    def bound_policy(self) -> EffectiveSandboxPolicy:
        return self.sandbox_policy

    def require_successor(self, current: Admission) -> None:
        if (not isinstance(current, AcceptedWorkspaceEditToolRequest)
                or self.command is not None and current.command != self.command
                or self.receipt is not None and current.receipt != self.receipt
                or self.failure is not None and current.failure != self.failure):
            raise ConversationOperationConflict("工作区编辑的命令和回执不可改写。")

    @model_validator(mode="after")
    def validate_workspace_edit(self) -> "AcceptedWorkspaceEditToolRequest":
        command = self.command
        if command is not None and (
            self.failure is not None or command.scope != self.execution_scope
            or command.request_digest != self.request_digest or command.policy != self.sandbox_policy
            or command.edit != self.arguments
        ):
            raise ValueError("workspace edit command does not match the admitted request")
        if self.receipt is not None and (command is None or self.receipt.command_digest != command.digest):
            raise ValueError("workspace edit receipt does not match its command")
        return self

    @property
    def retain_history(self) -> bool:
        return self.receipt is None and self.failure is None

    @property
    def can_read_existing(self) -> bool:
        return self.command is not None or self.failure is not None

    def unsettled(self, cancelled: Cancelled) -> bool:
        return self.command is not None and self.receipt is None
