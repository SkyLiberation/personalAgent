"""Single-use commands owned by ordinary MCP execution."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool import ToolBindingIdentity
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.contracts.tool_runtime import ApprovedToolDispatch

from .approvals import ApprovalClosure, ApprovalDecision
from .errors import ConversationOperationConflict

if TYPE_CHECKING:
    from personal_agent.capabilities.contracts.interaction import InteractionToolCallValidation
    from .interaction_views import ApprovalRequest
    from .models import DecisionFeedback, InteractionTrace
    from personal_agent.plugins.core.tools.step import ToolStepCall


class MCPApprovalCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    scope: ExecutionScope
    origin: ModelToolOrigin
    binding: ToolBindingIdentity
    tool_name: str
    arguments_json: str
    policy_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def require_approval_binding(self) -> MCPApprovalCommand:
        if (not self.scope.task_id or not self.scope.session_id or not self.scope.turn_id
                or not self.binding.server_id or not self.binding.remote_name
                or self.binding != self.binding.stable_contract()):
            raise ValueError("MCP 命令必须绑定原调用、主体、会话和稳定提供方")
        return self

    @classmethod
    def freeze(cls, call: ToolStepCall, policy_digest: str) -> MCPApprovalCommand:
        return cls(scope=call.scope, origin=call.origin, binding=call.action.binding.stable_contract(),
                   tool_name=call.action.tool_name, policy_digest=policy_digest,
                   arguments_json=json.dumps(call.action.arguments, ensure_ascii=False, sort_keys=True,
                                             separators=(",", ":"), allow_nan=False))

    @property
    def arguments(self) -> dict[str, JsonValue]:
        return json.loads(self.arguments_json)

    @property
    def digest(self) -> str:
        return canonical_digest(self)


class MCPApprovalOperation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    command: MCPApprovalCommand
    reason: str
    decision: ApprovalDecision | None = None
    closed_reason: ApprovalClosure | None = None

    def decide(self, decision: ApprovalDecision) -> MCPApprovalOperation:
        return self.model_copy(update={"decision": decision})

    @property
    def origin(self) -> ModelToolOrigin:
        return self.command.origin

    @property
    def pending_approval(self) -> bool:
        return self.decision is None and self.closed_reason is None

    @property
    def request_id(self) -> str:
        return self.command.scope.task_id

    @property
    def public_request(self) -> ApprovalRequest:
        from .interaction_views import ApprovalRequest, MCPApprovalDetails

        command = self.command
        return ApprovalRequest(request_id=self.request_id, reason=self.reason, command_digest=command.digest,
            details=MCPApprovalDetails(server_id=command.binding.server_id, tool_name=command.binding.remote_name,
                                       arguments=command.arguments))

    def project(self, trace: InteractionTrace) -> InteractionTrace:
        return trace.model_copy(update={"mcp_approvals": (*trace.mcp_approvals, self)})

    def dispatch_grant(self, call: ToolStepCall) -> ApprovedToolDispatch:
        command = self.command
        if self.decision != "approve" or command != MCPApprovalCommand.freeze(call, command.policy_digest):
            raise ConversationOperationConflict("审批决定与原操作不符")
        return ApprovedToolDispatch(command_digest=command.digest, scope=command.scope, origin=command.origin,
            tool_call_id=self.request_id, tool_name=command.tool_name, binding=call.action.binding,
            arguments_digest=canonical_digest(command.arguments), policy_digest=command.policy_digest)


def admit_mcp_approval(call: ToolStepCall, trace: InteractionTrace, validation: InteractionToolCallValidation,
                       *, can_submit: bool) -> MCPApprovalOperation | DecisionFeedback | None:
    from .models import DecisionFeedback

    action = call.action
    prior = next((item for item in trace.mcp_approvals if item.request_id == action.action_id), None)
    if validation.status == "require_confirmation":
        if validation.policy_digest is None or not can_submit:
            return DecisionFeedback(action_id=action.action_id, reason_code="permission_denied",
                                    message="此调用没有可用的审批处理器。", disposition="fail_closed")
        command = MCPApprovalCommand.freeze(call, validation.policy_digest)
        if prior is None:
            return MCPApprovalOperation(command=command, reason=validation.message)
        if prior.command == command and prior.decision == "approve":
            return None
    if prior is not None:
        message = "用户已拒绝此操作。" if prior.decision == "reject" else "原审批绑定或权限已变化。"
        return DecisionFeedback(action_id=action.action_id, reason_code="permission_denied",
                                message=message, disposition="fail_closed")
    return None


def validate_mcp_approval_progress(previous: tuple[MCPApprovalOperation, ...], current: tuple[MCPApprovalOperation, ...]) -> None:
    if (len(current) < len(previous) or len({item.request_id for item in current}) != len(current)
            or sum(item.pending_approval for item in current) > 1):
        raise ConversationOperationConflict("MCP 审批记录缺失或重复")
    for old, new in zip(previous, current):
        if old.command != new.command or old.reason != new.reason or (not old.pending_approval and old != new):
            raise ConversationOperationConflict("MCP 命令和既有决定不可改写")
