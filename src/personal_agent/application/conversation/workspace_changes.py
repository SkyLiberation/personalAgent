"""Conversation-owned commands for changes to one explicitly bound workspace."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from personal_agent.application.workspace.sandbox import EffectiveSandboxPolicy, SandboxBusy
from personal_agent.plugins.sandbox.sandbox_policy.policy import SandboxPolicyService
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope
from personal_agent.kernel.contracts.tool import ToolBindingIdentity
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin

from .approvals import ApprovalClosure, ApprovalDecision, CommandDigest
from .todo import TodoItemRef
from .errors import ConversationOperationConflict

MCP_WORKSPACE_CHANGED_BINDING_TEXT = "The workspace binding has changed. Submit a new change list within this step's workspace permissions."


if TYPE_CHECKING:
    from .interaction_views import ApprovalRequest
    from personal_agent.plugins.core.session_data.journal import SessionData
    from .models import ActionObservation, EffectiveToolCapability, InteractionTrace
    from personal_agent.plugins.core.tools.step import ToolStepCall, ToolStepHandler

WORKSPACE_CHANGES = "prepare_workspace_changes"
WORKSPACE_CHANGE_HANDLER = "workspace_change.v1"
Outcome = Literal["applied", "blocked", "unknown"]
ReceiptStatus = Literal["applied", "blocked", "unknown", "rejected"]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
PathArgument = Annotated[str, Field(min_length=1, max_length=1024)]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CreateDirectory(_Record):
    kind: Literal["create_directory"]
    path: PathArgument


class MoveFile(_Record):
    kind: Literal["move_file"]
    source: PathArgument
    destination: PathArgument


WorkspaceChange = Annotated[CreateDirectory | MoveFile, Field(discriminator="kind")]


class WorkspaceChangeArguments(_Record):
    changes: tuple[WorkspaceChange, ...] = Field(min_length=1, max_length=64)


class WorkspaceChangeCommand(_Record):
    scope: ExecutionScope
    binding_digest: Digest
    sandbox_policy: EffectiveSandboxPolicy
    arguments: WorkspaceChangeArguments
    decision_turn: int = Field(ge=1)
    todo_item: TodoItemRef | None = None

    @model_validator(mode="after")
    def require_call_scope(self):
        if self.scope.session_id is None or self.scope.turn_id is None or self.scope.task_id is None:
            raise ValueError("工作区命令必须绑定原会话和动作")
        shared = self.sandbox_policy.shared
        if shared is None or shared.writable:
            raise ValueError("工作区命令必须绑定只允许逐项批准的目录")
        return self

    @property
    def digest(self) -> str:
        return canonical_digest(self)


class WorkspaceChangeReceipt(_Record):
    command_digest: CommandDigest
    status: ReceiptStatus
    outcomes: tuple[Outcome, ...]


class WorkspaceChangeOperation(_Record):
    command: WorkspaceChangeCommand
    origin: ModelToolOrigin
    physical_bindings: tuple[ToolBindingIdentity, ...]
    outcomes: tuple[Outcome, ...] = ()
    dispatching: bool = False
    receipt: WorkspaceChangeReceipt | None = None
    decision: ApprovalDecision | None = None
    closed_reason: ApprovalClosure | None = None

    def decide(self, decision: ApprovalDecision) -> WorkspaceChangeOperation:
        # A live caller receives the rejection immediately. A parked native
        # caller materializes its receipt and model history together on resume.
        if decision == "reject" and self.origin.parent_call_id:
            receipt = WorkspaceChangeReceipt(command_digest=self.command.digest, status="rejected", outcomes=())
            return self.model_copy(update={"decision": decision, "receipt": receipt})
        return self.model_copy(update={"decision": decision})

    @property
    def request_id(self) -> str:
        return self.command.scope.task_id

    @property
    def public_request(self) -> ApprovalRequest:
        from .interaction_views import workspace_approval_request
        return workspace_approval_request(self)

    def project(self, trace: InteractionTrace) -> InteractionTrace:
        from .models import ToolCallInterval

        decision = trace.require_tool_decision(self.origin, self.request_id)
        if decision.step_no != self.command.decision_turn or trace.awaiting_approval:
            raise ConversationOperationConflict("工作区命令与原主模型步骤不一致")
        updates = {"workspace_changes": (*trace.workspace_changes, self)}
        if self.origin.parent_call_id is None:
            interval = ToolCallInterval(call_id=self.request_id, started_at=datetime.now(UTC),
                                        tool_name=WORKSPACE_CHANGES, tool_binding=_tool_binding(self.command.binding_digest))
            updates.update(model_decisions=trace.decisions_with_tool_intervals(self.origin, (interval,)),
                           usage=trace.usage.after_tool())
        return trace.model_copy(update=updates)

    @property
    def pending_approval(self) -> bool:
        return self.decision is None and self.closed_reason is None

    @model_validator(mode="after")
    def require_consistent_progress(self):
        changes = self.command.arguments.changes
        count = len(changes)
        if len(self.physical_bindings) != count or any(
            binding.remote_name != change.kind or binding.server_id is None
            or binding != binding.stable_contract()
            for binding, change in zip(self.physical_bindings, changes)
        ):
            raise ValueError("工作区清单缺少逐项匹配的稳定物理工具绑定")
        if len(self.outcomes) > count or (self.dispatching and len(self.outcomes) >= count):
            raise ValueError("工作区执行进度超出批准清单")
        if self.receipt is not None and (
            self.dispatching or self.receipt.outcomes != self.outcomes
            or self.receipt.command_digest != self.command.digest
        ):
            raise ValueError("工作区回执与命令或进度不一致")
        return self


WORKSPACE_CONFIRMATION_TEXT = "请审核清单中的工作区变更并确认是否执行。"
WORKSPACE_RECEIPT_TEXT = {
    "rejected": "你已拒绝这份工作区变更清单，未执行其中的操作。",
    "unknown": "工作区变更有操作结果未知，已停止后续派发。请先核对实际文件状态。",
    "blocked": "工作区变更被当前策略阻止，后续操作未执行。请查看已记录的执行结果。",
}


class WorkspaceChangeBinding(_Record):
    principal: AuthenticatedPrincipal
    session_id: str
    root: PathArgument
    digest: Digest

    @field_validator("root")
    @classmethod
    def valid_root(cls, value: str) -> str:
        return _canonical_path(value)


class WorkspaceChangePort(Protocol):
    def permitted(self, kind: Literal["create_directory", "move_file"], scope: ExecutionScope) -> bool: ...

    def binding_for(self, kind: Literal["create_directory", "move_file"]) -> ToolBindingIdentity: ...

    def validate_paths(self, change: WorkspaceChange) -> None: ...

    def dispatch(self, change: WorkspaceChange, scope: ExecutionScope, *,
                 origin: ModelToolOrigin, tool_call_id: str, command_digest: str) -> Outcome: ...


def _canonical_path(value: str) -> str:
    path = PurePosixPath(value)
    if (path.anchor != "/" or len(path.parts) < 2 or path.as_posix() != value
            or ".." in path.parts or "\\" in value or any(ord(c) < 32 for c in value)):
        raise ValueError("工作区路径必须是规范的 POSIX 绝对路径")
    return value


def change_paths(change: WorkspaceChange) -> tuple[str, ...]:
    paths = (change.path,) if isinstance(change, CreateDirectory) else (change.source, change.destination)
    return tuple(_canonical_path(path) for path in paths)


def _receipt_evidence(command: WorkspaceChangeCommand, receipt: WorkspaceChangeReceipt) -> list[str]:
    labels = {"applied": "执行成功", "blocked": "策略阻止", "unknown": "结果未知"}
    evidence = []
    for change, outcome in zip(command.arguments.changes, receipt.outcomes):
        action = (f"建目录 {change.path}" if isinstance(change, CreateDirectory)
                  else f"移动 {change.source} → {change.destination}")
        evidence.append(f"{labels[outcome]} · {action}")
    return evidence


def validate_workspace_progress(
    previous: tuple[WorkspaceChangeOperation, ...], current: tuple[WorkspaceChangeOperation, ...],
) -> None:
    if len(current) < len(previous):
        raise ConversationOperationConflict("工作区确认记录不可删除")
    for old, new in zip(previous, current):
        if (new.command != old.command or new.origin != old.origin or new.physical_bindings != old.physical_bindings
                or (old.decision is not None and old.decision != new.decision)
                or (old.closed_reason is not None and old.closed_reason != new.closed_reason)
                or new.outcomes[:len(old.outcomes)] != old.outcomes
                or (old.receipt is not None and old != new)):
            raise ConversationOperationConflict("工作区命令、既有执行进度和终态不可改写")


def _tool_binding(binding_digest: Digest) -> ToolBindingIdentity:
    return ToolBindingIdentity(
        operation_id=WORKSPACE_CHANGES, branch_id="workspace_approval",
        definition_digest=canonical_digest({
            "operation": WORKSPACE_CHANGES,
            "workspace": binding_digest,
            "input_schema": WorkspaceChangeArguments.model_json_schema(),
        }),
    )


class WorkspaceChangeService:
    def tool_handler(self) -> ToolStepHandler:
        from personal_agent.plugins.core.tools.step import ToolStepHandler

        return ToolStepHandler(WORKSPACE_CHANGE_HANDLER, tool_names=frozenset({WORKSPACE_CHANGES}),
                               prepare_approval=self.prepare_tool_call,
                               execute=self.execute_approved, local=True)

    def tool_capability(self, trace: InteractionTrace, source_platform: str) -> EffectiveToolCapability | None:
        from .models import EffectiveToolCapability

        if not self.visible(trace, source_platform):
            return None
        return EffectiveToolCapability(
            name=WORKSPACE_CHANGES,
            description=("Submit an ordered list of workspace changes for one user confirmation. Use absolute paths. "
                         "List directory creation before moves. Changes run in order after approval and receipts "
                         "return to this conversation. Submit this action alone."),
            input_schema=WorkspaceChangeArguments.model_json_schema(),
            strict=False, read_only=False, planning_safe=False, safely_retryable=False,
            binding=self.tool_binding, handler_key=WORKSPACE_CHANGE_HANDLER,
        )

    def prepare_tool_call(self, call: ToolStepCall, trace: InteractionTrace,
                          batch_size: int, todo_item: TodoItemRef | None) -> WorkspaceChangeOperation:
        if batch_size != 1:
            raise ValueError("请单独提交完整的工作区变更清单")
        if call.action.binding != self.tool_binding:
            raise PermissionError(MCP_WORKSPACE_CHANGED_BINDING_TEXT)
        return self.prepare(
            trace, source_platform=call.source_platform, action_id=call.action.action_id, origin=call.origin,
            arguments=WorkspaceChangeArguments.model_validate(call.action.arguments), todo_item=todo_item,
        )

    def __init__(
        self, binding: WorkspaceChangeBinding, port: WorkspaceChangePort,
        journal: SessionData, policies: SandboxPolicyService,
    ) -> None:
        self.binding = binding
        self._port = port
        self._journal = journal
        self._policies = policies

    @property
    def tool_binding(self) -> ToolBindingIdentity:
        return _tool_binding(self.binding.digest)

    def visible(self, trace: InteractionTrace, source_platform: str) -> bool:
        if (source_platform != "web" or trace.principal != self.binding.principal
                or trace.session_id != self.binding.session_id):
            return False
        scope = ExecutionScope(principal=trace.principal, turn_id=trace.turn_id,
                               session_id=trace.session_id)
        return all(self._port.permitted(kind, scope) for kind in ("create_directory", "move_file"))

    def prepare(
        self, trace: InteractionTrace, *, source_platform: str, action_id: str,
        origin: ModelToolOrigin, arguments: WorkspaceChangeArguments, todo_item: TodoItemRef | None,
    ) -> WorkspaceChangeOperation:
        if not self.visible(trace, source_platform):
            raise PermissionError("此会话没有工作区变更权限")
        decision = trace.require_tool_decision(origin, action_id)
        scope = ExecutionScope(principal=trace.principal, turn_id=trace.turn_id,
                               session_id=trace.session_id, task_id=action_id)
        sandbox_policy = self._policies.resolve(scope)
        shared = sandbox_policy.shared
        if shared is None or shared.logical_root != self.binding.root or shared.writable:
            raise PermissionError("此会话没有工作区变更权限")
        root = PurePosixPath(self.binding.root)
        changed: set[WorkspaceChange] = set()
        for change in arguments.changes:
            paths = change_paths(change)
            for path in paths:
                value = PurePosixPath(path)
                if value == root or not value.is_relative_to(root):
                    raise ValueError("变更路径必须位于授权工作区内")
            if len(paths) != len(set(paths)) or change in changed:
                raise ValueError("工作区清单含重复操作或相同源目标")
            self._port.validate_paths(change)
            changed.add(change)
        traces = self._journal.session_runs(principal=trace.principal, session_id=trace.session_id)
        for previous in traces:
            for operation in previous.workspace_changes:
                if operation.command.binding_digest != self.binding.digest:
                    continue
                if operation.receipt is None or operation.receipt.status == "unknown":
                    raise ConversationOperationConflict("已有未完成或结果未知的工作区变更")
                if (previous.turn_id == trace.turn_id
                        and operation.command.arguments == arguments):
                    raise ConversationOperationConflict("相同工作区清单已有决定与回执")
        command = WorkspaceChangeCommand(
            scope=scope,
            binding_digest=self.binding.digest,
            sandbox_policy=sandbox_policy,
            arguments=arguments,
            decision_turn=decision.step_no,
            todo_item=todo_item,
        )
        return WorkspaceChangeOperation(command=command, origin=origin,
                                        physical_bindings=self._physical_bindings(arguments))

    def _physical_bindings(self, arguments: WorkspaceChangeArguments) -> tuple[ToolBindingIdentity, ...]:
        return tuple(self._port.binding_for(change.kind) for change in arguments.changes)

    def execute_approved(self, call: ToolStepCall) -> ActionObservation:
        from .models import ActionObservation

        trace = self._journal.get(call.scope.turn_id)
        operation = next(item for item in trace.workspace_changes if item.request_id == call.action.action_id)
        if (operation.origin != call.origin or operation.command.scope != call.scope
                or operation.command.arguments != WorkspaceChangeArguments.model_validate(call.action.arguments)
                or _tool_binding(operation.command.binding_digest) != call.action.binding or operation.decision != "approve"):
            raise ConversationOperationConflict("审批决定与工作区操作不符")
        receipt = self.execute_decision(operation, permitted=not trace.execution_restrictions
                                        and self.visible(trace, call.source_platform))
        status = {"applied": "succeeded", "unknown": "unknown"}.get(receipt.status, "failed")
        payload = {"ok": status == "succeeded", "data": receipt.model_dump(mode="json")}
        if status != "succeeded":
            payload["error"] = WORKSPACE_RECEIPT_TEXT[receipt.status]
        return ActionObservation(
            kind="tool_result", action_id=operation.request_id, capability_id=WORKSPACE_CHANGES,
            status=status, evidence_eligible=status != "unknown", payload=payload,
            execution_request_digest=operation.command.digest,
        )

    def execute_decision(self, operation: WorkspaceChangeOperation, *, permitted: bool) -> WorkspaceChangeReceipt:
        decision = operation.decision
        if decision is None:
            raise ConversationOperationConflict("未取得工作区命令的决定")
        if operation.receipt is not None:
            return operation.receipt
        if decision == "reject":
            if operation.dispatching or operation.outcomes:
                raise ConversationOperationConflict("工作区命令已经开始执行")
            return self._finish(operation, "rejected", ())
        if operation.dispatching:
            return self._finish(operation, "unknown", (*operation.outcomes, "unknown"))
        if (not permitted or operation.command.binding_digest != self.binding.digest
                or operation.physical_bindings != self._physical_bindings(operation.command.arguments)):
            return self._finish(operation, "blocked", (*operation.outcomes, "blocked"))
        changes = operation.command.arguments.changes
        start = len(operation.outcomes)
        for index in range(start, len(changes)):
            change = changes[index]
            scope = operation.command.scope.model_copy(update={"task_id": f"{operation.command.scope.task_id}:{index}"})
            with ExitStack() as dispatch:
                try:
                    dispatch.enter_context(self._policies.dispatch(scope, operation.command.sandbox_policy))
                    permitted = self._port.permitted(change.kind, scope)
                    if permitted:
                        self._port.validate_paths(change)
                except SandboxBusy as exc:
                    raise ConversationOperationConflict("工作区正在使用，请在操作结束后重新批准原清单") from exc
                except OSError:
                    permitted = False
                if not permitted:
                    return self._finish(operation, "blocked", (*operation.outcomes, "blocked"))
                operation = operation.model_copy(update={"dispatching": True})
                persist_workspace_operation(self._journal, operation)
                outcome = self._port.dispatch(change, scope, origin=operation.origin,
                                              tool_call_id=operation.command.scope.task_id, command_digest=operation.command.digest)
                operation = operation.model_copy(update={
                    "dispatching": False, "outcomes": (*operation.outcomes, outcome),
                })
                if outcome != "applied" or index + 1 == len(changes):
                    return self._finish(operation, outcome, operation.outcomes)
                persist_workspace_operation(self._journal, operation)
        raise AssertionError("approved workspace changes must be nonempty")

    def _finish(
        self, operation: WorkspaceChangeOperation, status: ReceiptStatus, outcomes: tuple[Outcome, ...],
    ) -> WorkspaceChangeReceipt:
        return finish_workspace_operation(self._journal, operation, status, outcomes)


def finish_workspace_operation(journal: SessionData, operation: WorkspaceChangeOperation,
                               status: ReceiptStatus, outcomes: tuple[Outcome, ...]) -> WorkspaceChangeReceipt:
    receipt = WorkspaceChangeReceipt(command_digest=operation.command.digest, status=status, outcomes=outcomes)
    persist_workspace_operation(journal, operation.model_copy(update={
        "outcomes": outcomes, "dispatching": False, "receipt": receipt,
    }))
    return receipt


def resume_workspace_changes(trace: InteractionTrace, journal: SessionData,
                             owner: WorkspaceChangeService | None, *,
                             permitted: Callable[[InteractionTrace], bool]) -> InteractionTrace:
    for operation in trace.workspace_changes:
        if operation.decision is not None and operation.receipt is None:
            if owner is None or operation.origin.parent_call_id is not None:
                settle_unavailable_workspace(journal, operation)
            else:
                owner.execute_decision(operation, permitted=permitted(trace))
            trace = journal.get(trace.turn_id)
    return trace


def settle_unavailable_workspace(journal: SessionData, operation: WorkspaceChangeOperation) -> None:
    if operation.decision == "reject":
        finish_workspace_operation(journal, operation, "rejected", ())
        return
    status = "unknown" if operation.dispatching else "blocked"
    finish_workspace_operation(journal, operation, status, (*operation.outcomes, status))


def persist_workspace_operation(journal: SessionData, operation: WorkspaceChangeOperation) -> None:
    from .models import ActionObservation

    command = operation.command
    def update(trace):
        decision = trace.require_tool_decision(operation.origin, command.scope.task_id)
        records = tuple(operation if item.command == command else item for item in trace.workspace_changes)
        if operation.origin.parent_call_id is not None:
            return trace.model_copy(update={"revision": trace.revision + 1, "workspace_changes": records})
        interval = next(item for item in decision.tool_intervals if item.call_id == command.scope.task_id)
        if operation.dispatching and not interval.accepted:
            interval = interval.model_copy(update={"accepted": True})
        receipt = operation.receipt
        if receipt is not None:
            interval = interval.settle(datetime.now(UTC))
        updates = {
            "revision": trace.revision + 1,
            "workspace_changes": records,
            "model_decisions": tuple(
                (record.consume() if receipt is not None else record).with_tool_intervals((interval,))
                if record == decision else record for record in trace.model_decisions
            ),
        }
        if receipt is not None:
            updates.update(
                inputs=(*trace.inputs, ActionObservation(
                    kind="tool_result", action_id=command.scope.task_id, capability_id=WORKSPACE_CHANGES,
                    status={"applied": "succeeded", "unknown": "unknown"}.get(receipt.status, "failed"),
                    evidence_eligible=receipt.status != "unknown",
                    todo_item=command.todo_item, execution_request_digest=command.digest,
                    payload={"receipt": receipt.model_dump(mode="json"),
                             "execution_facts": _receipt_evidence(command, receipt)},
                )),
                execution_order=(*trace.execution_order, command.scope.task_id),
            )
        return trace.model_copy(update=updates)
    journal.update(command.scope, update)
