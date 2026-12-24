"""Resolve delegated process access without giving a child its own workspace binding."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from personal_agent.application.bash_execution.models import BashExecutionAuthorization
from personal_agent.application.conversation.bash_authorization import (
    delegated_bash_parent,
    require_bash_authorization,
)
from personal_agent.application.conversation.models import DelegatedTurnSource
from personal_agent.application.workspace.sandbox import EffectiveSandboxPolicy
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData
from personal_agent.plugins.sandbox.sandbox_policy.policy import SandboxPolicyService


@dataclass(frozen=True, slots=True)
class BashSandbox:
    policies: SandboxPolicyService
    journal: ReadonlySessionData
    authorization: BashExecutionAuthorization | None

    def owner(self, scope: ExecutionScope) -> ExecutionScope:
        auth = self.authorization
        if auth is None or scope.session_id == auth.conversation_id:
            return scope
        trace = self.journal.get(scope.turn_id) if scope.turn_id is not None else None
        if (trace is None or trace.principal != scope.principal or trace.session_id != scope.session_id
                or not isinstance(trace.input_source, DelegatedTurnSource)):
            raise PermissionError("子轮缺少可信委托来源")
        require_bash_authorization(trace, auth, self.journal)
        parent = trace.input_source.parent
        return ExecutionScope(principal=parent.principal, session_id=parent.session_id, turn_id=parent.turn_id)

    def resolve(self, scope: ExecutionScope) -> EffectiveSandboxPolicy:
        return self.policies.resolve(self.owner(scope))

    @contextmanager
    def dispatch(self, scope: ExecutionScope, expected: EffectiveSandboxPolicy) -> Iterator[None]:
        owner = self.owner(scope)
        with self.policies.dispatch(owner, expected):
            if owner != scope:
                trace = self.journal.get(scope.turn_id)
                if (trace is None or not isinstance(trace.input_source, DelegatedTurnSource)
                        or delegated_bash_parent(trace.input_source, self.authorization, self.journal) is None):
                    raise PermissionError("子轮委托已失效")
            yield
