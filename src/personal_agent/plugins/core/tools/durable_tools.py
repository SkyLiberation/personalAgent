"""Common admission and recovery protocol for operations that cross a durable boundary."""

from abc import ABC, abstractmethod
from typing import ClassVar, TypedDict

from pydantic import BaseModel

from personal_agent.application.conversation.execution_time import deadline_elapsed
from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.models import (
    ActionObservation,
    DecisionFeedback,
    InteractionTrace,
    ToolCallInterval,
    ToolCallProposal,
)
from personal_agent.application.conversation.ports import ConversationRevisionStore
from personal_agent.application.conversation.records import AcceptedToolRequest
from personal_agent.application.conversation.todo import TodoItemRef
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool import ToolBindingIdentity
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.contracts.tool_runtime import accepted_tool_request_digest

from .admission import accept_tool_request, accepted_tool_request
from .step import ToolStepCall

SERVICE_EXECUTION_PERMISSION_REPAIR = (
    'Use capabilities available to this task, or explain that an authorized execution '
    'environment is missing.'
)

SERVICE_EXPERIMENT_MUTATION_DEADLINE_TEXT = 'The experiment runtime limit has been reached; no new mutation call can be dispatched.'


class AdmissionFields(TypedDict):
    execution_scope: ExecutionScope
    action_id: str
    origin: ModelToolOrigin
    binding: ToolBindingIdentity
    request_digest: str
    todo_item: TodoItemRef | None


def admission_fields(call: ToolStepCall, arguments: BaseModel, todo_item: TodoItemRef | None) -> AdmissionFields:
    action = call.action
    return AdmissionFields(
        execution_scope=call.scope, action_id=action.action_id, origin=call.origin,
        binding=action.binding, todo_item=todo_item,
        request_digest=accepted_tool_request_digest(
            execution_scope=call.scope, action_id=action.action_id, tool_name=action.tool_name, arguments=arguments,
        ),
    )


def require_execution_budget(trace: InteractionTrace, deployment_digest: str | None) -> None:
    if deployment_digest is None or trace.run_deadline_at is None or trace.max_execution_seconds is None:
        raise PermissionError("当前运行没有绑定获准的执行配置、截止和额度")


class DurableToolPolicy(ABC):
    name: ClassVar[str]

    def __init__(self, journal: ConversationRevisionStore) -> None:
        self._journal = journal

    def has_execution_permission(self, trace: InteractionTrace | None) -> bool:
        return True

    def visible(self, trace: InteractionTrace) -> bool:
        return self.has_execution_permission(trace)

    @abstractmethod
    def prepare(self, call: ToolStepCall, todo_item: TodoItemRef | None) -> AcceptedToolRequest: ...

    def freeze(self, trace: InteractionTrace, request: AcceptedToolRequest) -> AcceptedToolRequest:
        return request

    def accept(self, call: ToolStepCall, *, todo_item: TodoItemRef | None, interval: ToolCallInterval) -> None:
        request = self.prepare(call, todo_item)
        if request.tool_name != call.action.tool_name or request.tool_name != self.name:
            raise ConversationOperationConflict("工具请求与受理策略不匹配")
        accept_tool_request(self._journal, request, interval, self.freeze)

    def can_read_existing_execution(self, trace: InteractionTrace, action_id: str) -> bool:
        request = trace.accepted_request(action_id)
        return request is not None and request.can_read_existing

    def dispatch_rejection(self, trace: InteractionTrace, action_id: str) -> dict[str, object] | None:
        if deadline_elapsed(trace.run_deadline_at):
            record = trace.accepted_request(action_id)
            if record is None or record.process is None:
                return {
                    "ok": False, "error_kind": "permission", "data": None, "evidence": [],
                    "error": SERVICE_EXPERIMENT_MUTATION_DEADLINE_TEXT,
                }
        return None

    @staticmethod
    def accepted_digest(trace: InteractionTrace, call: ToolStepCall) -> str:
        request = accepted_tool_request(trace, call.scope, call.action.action_id)
        if request.origin != call.origin:
            raise ConversationOperationConflict("派发来源与已接受工具请求不一致")
        return request.request_digest

    def recover_observation(self, trace: InteractionTrace, request: AcceptedToolRequest) -> ActionObservation | None:
        return None

    def record_success(self, scope: ExecutionScope, action_id: str, result: dict[str, object]) -> None:
        pass

    def record_failure(self, scope: ExecutionScope, observation: ActionObservation) -> None:
        pass


class DurableTools:
    """Index only the policies installed with this session's tool definitions."""

    def __init__(self, policies: tuple[DurableToolPolicy, ...], journal: ConversationRevisionStore) -> None:
        self._policies = {policy.name: policy for policy in policies}
        if len(self._policies) != len(policies):
            raise ValueError("同一操作不能绑定多个持久策略")
        self._journal = journal

    def policy(self, tool_name: str) -> DurableToolPolicy | None:
        return self._policies.get(tool_name)

    def recovery_policy(self, request: AcceptedToolRequest) -> DurableToolPolicy:
        policy = self.policy(request.tool_name)
        if policy is None:
            raise ConversationOperationConflict("原工具的持久执行策略当前不可用")
        return policy

    def allows(self, tool_name: str, trace: InteractionTrace) -> bool:
        policy = self.policy(tool_name)
        return policy is None or policy.visible(trace)

    def permission_feedback(self, action: ToolCallProposal, *, run_ref: str) -> DecisionFeedback | None:
        policy = self.policy(action.tool_name)
        if policy is None or policy.has_execution_permission(self._journal.get(run_ref)):
            return None
        return DecisionFeedback(
            action_id=action.action_id, reason_code="capability_missing",
            message='This task has no bound execution permission for that tool.',
            immutable_fields=("action_id",),
            required_repair=SERVICE_EXECUTION_PERMISSION_REPAIR,
            disposition="fail_closed",
        )
