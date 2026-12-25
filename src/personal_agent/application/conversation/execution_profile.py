"""Bind one authorized execution profile and keep its delivery requirement through resume."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from personal_agent.application.artifacts.models import ContentDigest
from personal_agent.application.bash_execution.models import BashExecutionAuthorization
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId
from personal_agent.kernel.contracts.prompt import PromptSpec

from .analysis_tasks import TaskHistorySource
from .bash_authorization import delegated_bash_parent, require_bash_authorization
from .errors import ConversationFailure
from .models import DecisionFeedback, DelegatedTurnSource, InteractionTrace, TurnInputSource

SERVICE_EXPERIMENT_RESTORE_VALIDATION_UNAVAILABLE_TEXT = 'Experiment completion validation is unavailable; the completed answer cannot be restored.'

SERVICE_EXPERIMENT_DELIVERY_CHECK_UNAVAILABLE_TEXT = 'The experiment delivery service is unavailable; the report submission cannot be checked.'

EXECUTION_RESTRICTION_ACTIVE_TEXT = PromptSpec('conversation.execution_restriction.active', 'v1-direct-turn-en.1', 'Execution restriction for this turn: {mode}.')


@dataclass(frozen=True, slots=True)
class ExecutionLimits:
    deadline: datetime | None
    max_seconds: float | None = None
    deployment_digest: ContentDigest | None = None
    bash_authorization_digest: ContentDigest | None = None


class Deployment(Protocol):
    @property
    def digest(self) -> ContentDigest: ...

    @property
    def instruction(self) -> PromptSpec: ...

    def bind(self, principal: AuthenticatedPrincipal, attachments: tuple[ResourceRef, ...],
             now: datetime) -> ExecutionLimits | None: ...

    def verify(self, trace: InteractionTrace, *, restoring: bool) -> DecisionFeedback | None: ...


@dataclass(frozen=True, slots=True)
class ExecutionProfiles:
    journal: TaskHistorySource
    authorization: BashExecutionAuthorization | None
    deployment: Deployment | None

    def bind(self, principal: AuthenticatedPrincipal, session: SessionId, attachments: tuple[ResourceRef, ...],
             source: TurnInputSource | None, activation_deadline: datetime | None, now: datetime,
             *, inherit: InteractionTrace | None) -> ExecutionLimits:
        authorization = self.authorization
        if isinstance(source, DelegatedTurnSource):
            parent = delegated_bash_parent(source, authorization, self.journal)
            if parent is None:
                return ExecutionLimits(activation_deadline)
            if activation_deadline is None:
                raise PermissionError("子轮次 Bash 缺少原激活截止时间")
            deadline = min(parent.run_deadline_at, activation_deadline)
        elif (authorization is not None and authorization.authorized_principal == principal
              and authorization.conversation_id == session
              and (inherit is None or inherit.bash_authorization_digest is not None)):
            deadline = now + timedelta(seconds=authorization.turn_timeout_seconds)
        else:
            if self.deployment is not None and (inherit is None or inherit.deployment_digest is not None):
                limits = self.deployment.bind(principal, attachments, now)
                if limits is not None:
                    return limits
            return ExecutionLimits(activation_deadline)
        if authorization is None or any(
            item.bash_authorization_digest is not None
            and item.bash_authorization_digest != authorization.authorization_digest
            for item in self.journal.session_runs(principal=principal, session_id=session)
        ):
            raise PermissionError("同一分析对话不能更换授权身份并重置额度")
        return ExecutionLimits(deadline, authorization.max_execution_seconds,
                               bash_authorization_digest=authorization.authorization_digest)

    def require_binding(self, trace: InteractionTrace) -> None:
        if trace.deployment_digest is not None and (
                self.deployment is None or self.deployment.digest != trace.deployment_digest):
            raise PermissionError("original experiment deployment is no longer available")
        if trace.bash_authorization_digest is not None:
            require_bash_authorization(trace, self.authorization, self.journal)

    def instruction(self, trace: InteractionTrace) -> PromptSpec | None:
        if trace.deployment_digest is None:
            return None
        self.require_binding(trace)
        assert self.deployment is not None
        return self.deployment.instruction

    def verify(self, trace: InteractionTrace, *, restoring: bool) -> DecisionFeedback | None:
        if trace.deployment_digest is None:
            return None
        if self.deployment is None:
            message = (
                SERVICE_EXPERIMENT_RESTORE_VALIDATION_UNAVAILABLE_TEXT if restoring
                else SERVICE_EXPERIMENT_DELIVERY_CHECK_UNAVAILABLE_TEXT
            )
            raise ConversationFailure(message)
        self.require_binding(trace)
        return self.deployment.verify(trace, restoring=restoring)
