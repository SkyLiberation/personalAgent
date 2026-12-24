from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import count
from threading import Condition
from time import perf_counter
from typing import Any

from personal_agent.capabilities.contracts.grants import (
    AtomicCapabilityGrant,
    ProcedureNodeGrant,
)
from personal_agent.capabilities.contracts.interaction import (
    InteractionToolCallValidation,
)
from personal_agent.capabilities.events import CapabilityEvents, ToolExecution
from personal_agent.capabilities.tool_hooks import ToolStages
from personal_agent.governance.policy import PolicyEngine
from personal_agent.governance.tool_pipeline import Attempt, Dispatch, ToolPipeline
from personal_agent.governance.tool_policies import ToolLimits
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.policy import (
    PolicyDecision,
    PolicyDecisionEvent,
    PolicyEvaluator,
    PolicyInput,
)
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.contracts.tool import (
    ToolArtifact,
    ToolAuditCall,
    ToolCallerTimeout,
    ToolDefinition,
    ToolErrorKind,
    ToolExecutionAttempt,
    ToolInvocationEvent,
)
from personal_agent.kernel.contracts.tool_runtime import (
    ApprovedToolDispatch,
    ToolAuditSink,
    ToolGatewayContext,
)
from personal_agent.kernel.observability import (
    PolicyDecisionRecorder,
    _current_langsmith_run_id,
    record_tool_audit,
)
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS
from personal_agent.tools.base import tool_failure, tool_invocation_event, url_allowed

logger = logging.getLogger(__name__)


_EXTERNAL_NETWORK_EFFECTS = frozenset({"external_network", "send_external"})


@dataclass(slots=True)
class InMemoryToolAuditSink:
    events: list[ToolInvocationEvent] = field(default_factory=list)
    attempts: dict[int, dict[str, ToolExecutionAttempt]] = field(default_factory=dict)
    _ids: count = field(default_factory=lambda: count(1))

    def begin_call(self, call: ToolAuditCall) -> int:
        audit_id = next(self._ids)
        self.attempts[audit_id] = {}
        return audit_id

    def enter_attempt(self, audit_id: int, attempt: ToolExecutionAttempt) -> None:
        self.attempts[audit_id][attempt.attempt_id] = attempt

    def exit_attempt(self, audit_id: int, attempt: ToolExecutionAttempt) -> None:
        self.attempts[audit_id][attempt.attempt_id] = attempt

    def finish_call(self, audit_id: int, event: ToolInvocationEvent) -> None:
        self.events.append(event)


@dataclass(frozen=True, slots=True)
class _PolicyViolation:
    message: str
    kind: ToolErrorKind = "permission"


class ToolGateway:
    """Authorize and execute one already selected tool definition."""

    def __init__(
        self,
        audit_sink: ToolAuditSink | None = None,
        *,
        policy_engine: PolicyEvaluator | None = None,
        policy_decisions: PolicyDecisionRecorder | None = None,
        capability_events: CapabilityEvents | None = None,
        stages: ToolStages, limits: ToolLimits,
        current: Callable[[ToolDefinition], bool] | None = None,
        retain_dispatch: Callable[[ExecutionScope, str, ToolArtifact], ResourceRef | None] | None = None,
        prompts: PromptCatalog = DEFAULT_PROMPTS,
        authorize_dispatch: Callable[[ToolDefinition, dict[str, Any], ToolGatewayContext], bool] | None = None,
    ) -> None:
        self._events = capability_events or CapabilityEvents()
        self._prompts = prompts
        self._authorize_dispatch = authorize_dispatch
        self._retain_dispatch = retain_dispatch
        self.audit_sink = audit_sink
        self._policy = policy_engine or PolicyEngine(prompts=prompts)
        self._policy_decisions = policy_decisions or PolicyDecisionRecorder()
        self._pipeline = ToolPipeline(prompts, self._events, stages, limits, current)
        self._retry = limits.retry
        self._drain = Condition()
        self._active = 0
        self._closed = False

    def stop_accepting(self) -> None:
        with self._drain:
            self._closed = True

    def close(self) -> None:
        # A synchronous call or a policy may still be using plugin resources.
        self.stop_accepting()
        with self._drain:
            self._drain.wait_for(lambda: not self._active)
        self._pipeline.close()

    def invoke(
        self,
        definition: ToolDefinition,
        args: dict[str, Any],
        context: ToolGatewayContext,
        *,
        grant: AtomicCapabilityGrant | ProcedureNodeGrant | None = None,
        approval: ApprovedToolDispatch | None = None,
    ) -> dict[str, Any]:
        with self._drain:
            if self._closed:
                return tool_failure("工具派发已关闭。", error_kind="not_executed").model_dump(mode="json")
            self._active += 1
        try:
            output = self._events.invoke(
                ToolExecution(context.execution_scope, context.tool_call_id, definition.name),
                lambda: self._invoke(definition, args, context, grant, approval),
                succeeded=lambda result: result.ok,
            )
            return output.model_dump(mode="json")
        finally:
            with self._drain:
                self._active -= 1
                self._drain.notify_all()

    def _invoke(
        self, definition: ToolDefinition, args: dict[str, Any], context: ToolGatewayContext,
        grant: AtomicCapabilityGrant | ProcedureNodeGrant | None, approval: ApprovedToolDispatch | None,
    ) -> ToolArtifact:
        confirmed = False
        approval_error = None
        if approval is not None:
            preflight = self.interaction_preflight(definition, args, context)
            confirmed = (preflight.status == "require_confirmation"
                         and preflight.policy_digest == approval.policy_digest
                         and approval.matches(definition.name, definition.binding, args, context))
            if not confirmed:
                approval_error = _PolicyViolation("原批准的工具、参数、策略或执行范围已变化。")
        started = perf_counter()
        deadline_error = None
        try:
            context = self._pipeline.with_deadline(definition, context, started)
        except Exception:
            logger.exception("工具超时策略失败")
            deadline_error = _PolicyViolation("工具超时策略失败。", kind="not_executed")
        scope = context.execution_scope
        call = ToolAuditCall(
            tool_name=definition.name, binding=definition.binding, tool_call_id=context.tool_call_id,
            origin=context.origin, user_id=scope.principal.principal_id, session_id=scope.session_id,
            turn_id=scope.turn_id, run_id=scope.run_id, execution_mode=context.execution_mode,
        )
        audit_id = self.audit_sink.begin_call(call) if self.audit_sink is not None else None
        violation = (
            approval_error or deadline_error or self._validate_execution_grant(definition, args, context, grant)
            or self._validate_dispatch_permissions(
                definition, args, context, confirmed=confirmed, record_allowed=True,
            )
        )
        if violation is not None:
            dispatch = Dispatch(tool_failure(violation.message, error_kind=violation.kind))
        else:
            try:
                arguments = definition.validate_arguments(args)
            except Exception as exc:
                dispatch = Dispatch(tool_failure(str(exc)[:500], error_kind="invalid_param"))
            else:
                dispatch = self._dispatch(definition, arguments, context, raw=args, audit_id=audit_id, confirmed=confirmed)

        output = dispatch.output
        validation_error = self._pipeline.check(
            ToolExecution(scope, context.tool_call_id, definition.name), definition, dispatch)
        if validation_error is not None:
            output = tool_failure(validation_error, error_kind="invalid_result").model_copy(
                update={"dispatch_settled": output.dispatch_settled})

        self._record_invocation(
            definition, args, dispatch.output, call, scope, audit_id, (perf_counter() - started) * 1000,
            timed_out=dispatch.timed_out, caller_timeout=dispatch.caller_timeout,
            rate_limited=dispatch.rate_limited, confirmed=confirmed,
            result_validation_error=validation_error,
        )
        return output

    def _dispatch(
        self, definition: ToolDefinition, arguments: Any, context: ToolGatewayContext, *,
        raw: dict[str, Any], audit_id: int | None, confirmed: bool,
    ) -> Dispatch:
        governance = definition.governance
        attempts = 0
        provider_timed_out = False
        while True:
            dispatch = self._pipeline.execute(
                Attempt(definition, context, attempts, provider_timed_out), arguments, self.audit_sink, audit_id, raw)
            if dispatch.rate_limited or dispatch.caller_timeout is not None or dispatch.policy_error is not None:
                return dispatch
            output = dispatch.output
            attempts += 1
            provider_timed_out = dispatch.timed_out
            if (
                self._retry is None or output.ok or not output.dispatch_settled or confirmed
                or output.error_kind in {"unknown", "not_executed", "permission"}
                or not governance.retry_safe or governance.business_effect != "read"
                or attempts > governance.max_retries
            ):
                return dispatch
            try:
                backoff = self._retry(governance, attempts, output.model_copy(deep=True))
                if backoff is None:
                    return dispatch
                if not math.isfinite(backoff) or backoff < 0:
                    raise ValueError("无效的工具重试等待时间")
            except Exception:
                logger.exception("重试策略失败，保留本次执行回执")
                return dispatch
            if context.deadline is not None and perf_counter() + backoff >= context.deadline:
                return dispatch
            if backoff > 0:
                time.sleep(backoff)
            violation = self._validate_dispatch_permissions(
                definition, raw, context, confirmed=confirmed, record_allowed=False)
            if violation is not None:
                return Dispatch(tool_failure(violation.message, error_kind=violation.kind), timed_out=provider_timed_out)

    def interaction_preflight(
        self, definition: ToolDefinition, args: dict[str, Any], context: ToolGatewayContext,
    ) -> InteractionToolCallValidation:
        decision = self.policy_decision(definition, principal=context.execution_scope.principal,
                                        source_platform=context.source_platform, execution_mode=context.execution_mode)
        if not decision.allowed:
            self._record_policy_decision(definition, context, decision)
        if not (decision.allowed or decision.needs_confirmation):
            return InteractionToolCallValidation(status="permission_denied", message=decision.reason)
        if (violation := self._validate_access(definition, args, context)) is not None:
            return InteractionToolCallValidation(status="permission_denied", message=violation.message)
        if decision.needs_confirmation:
            return InteractionToolCallValidation(status="require_confirmation", message=decision.reason,
                policy_digest=canonical_digest({"binding": definition.binding.stable_contract().model_dump(mode="json"),
                                               "rule": decision.rule, "reason": decision.reason,
                                               "obligations": decision.obligations}))
        return InteractionToolCallValidation(status="accepted")

    def _validate_dispatch_permissions(
        self, definition: ToolDefinition, args: dict[str, Any], context: ToolGatewayContext, *,
        confirmed: bool, record_allowed: bool,
    ) -> _PolicyViolation | None:
        return (
            self._validate_policy(definition, context, confirmed=confirmed, record_allowed=record_allowed)
            or self._validate_access(definition, args, context)
        )

    def _validate_policy(
        self,
        definition: ToolDefinition,
        context: ToolGatewayContext,
        *,
        confirmed: bool,
        record_allowed: bool = True,
    ) -> _PolicyViolation | None:
        decision = self.policy_decision(
            definition, principal=context.execution_scope.principal,
            source_platform=context.source_platform, execution_mode=context.execution_mode,
            react_allowed_tools=context.react_allowed_tools,
            confirmed=confirmed,
        )
        if record_allowed or not decision.allowed:
            self._record_policy_decision(definition, context, decision)
        if not decision.allowed:
            return _PolicyViolation(decision.reason, kind=decision.error_kind)
        return None

    def _validate_access(
        self, definition: ToolDefinition, args: dict[str, Any], context: ToolGatewayContext,
    ) -> _PolicyViolation | None:
        if (violation := self._validate_external_access(definition, args)) is not None:
            return violation
        if self._authorize_dispatch is not None and not self._authorize_dispatch(definition, args, context):
            return _PolicyViolation("操作目标超出当前任务的执行授权。")
        return None

    def policy_decision(
        self,
        definition: ToolDefinition,
        *,
        principal: AuthenticatedPrincipal,
        source_platform: str | None,
        execution_mode: str = "direct",
        react_allowed_tools: frozenset[str] = frozenset(),
        confirmed: bool = False,
    ) -> PolicyDecision:
        governance = definition.governance
        return self._policy.evaluate(
            PolicyInput(
                action="tool_call",
                principal=principal,
                source_platform=source_platform,
                execution_mode=execution_mode,
                tool_name=definition.name,
                risk_level=governance.risk_level,
                requires_confirmation=governance.requires_confirmation,
                side_effects=tuple(governance.side_effects),
                permission_scope=governance.permission_scope,
                react_allowed_tools=react_allowed_tools,
                confirmed=confirmed,
            )
        )

    @staticmethod
    def _validate_execution_grant(
        definition: ToolDefinition,
        args: dict[str, Any],
        context: ToolGatewayContext,
        grant: AtomicCapabilityGrant | ProcedureNodeGrant | None,
    ) -> _PolicyViolation | None:
        if context.execution_mode == "direct":
            return None
        if grant is None:
            return _PolicyViolation(
                "agent tool dispatch requires a leaf execution grant"
            )
        tool_name = definition.name
        bound_name = grant.provider_binding_ref.rsplit(":", 1)[-1]
        if bound_name != tool_name:
            return _PolicyViolation("execution grant is bound to a different tool")
        if (
            (
                context.execution_scope.logical_subgoal_id
                or context.execution_scope.task_id
            )
            and isinstance(grant, AtomicCapabilityGrant)
            and grant.action_ref
            != (
                context.execution_scope.logical_subgoal_id
                or context.execution_scope.task_id
            )
        ):
            return _PolicyViolation(
                "execution grant is bound to a different invocation"
            )
        locator = grant.granted_resource_selector.locator
        if locator is not None and definition.binding.server_id is not None:
            locator_arg = definition.resource_locator_arg
            if not isinstance(locator_arg, str) or not locator_arg:
                return _PolicyViolation(
                    "scoped MCP dispatch has no declared resource locator binding"
                )
            if args.get(locator_arg) != locator:
                return _PolicyViolation(
                    "MCP tool input does not match the resource locator frozen by the grant"
                )
        return None

    def _record_policy_decision(
        self,
        definition: ToolDefinition,
        context: ToolGatewayContext,
        decision: PolicyDecision,
    ) -> None:
        governance = definition.governance
        self._policy_decisions.record(
            PolicyDecisionEvent(
                action="tool_call",
                effect=decision.effect,
                rule=decision.rule,
                reason=decision.reason,
                tool_name=definition.name,
                permission_scope=governance.permission_scope,
                risk_level=governance.risk_level,
                user_id=context.execution_scope.principal.principal_id,
                session_id=context.execution_scope.session_id,
                source_platform=context.source_platform,
                execution_mode=context.execution_mode,
                turn_id=context.execution_scope.turn_id,
                run_id=context.execution_scope.run_id,
            ),
            audit_required=governance.audit_required,
        )

    def _validate_external_access(
        self,
        definition: ToolDefinition,
        args: dict[str, Any],
    ) -> _PolicyViolation | None:
        """Enforce domain allow-listing on external-network tool arguments."""
        governance = definition.governance
        if not _EXTERNAL_NETWORK_EFFECTS.intersection(governance.side_effects):
            return None
        if not governance.allowed_domains:
            return None
        for value in args.values():
            if not isinstance(value, str) or "://" not in value:
                continue
            if not url_allowed(value, governance.allowed_domains):
                return _PolicyViolation(
                    self._prompts.render('tool_gateway.domain_denied', tool_name=definition.name),
                    kind="permission",
                )
        return None

    def _record_invocation(
        self,
        definition: ToolDefinition,
        args: dict[str, Any],
        output: ToolArtifact,
        call: ToolAuditCall,
        scope: ExecutionScope,
        audit_id: int | None,
        latency_ms: float,
        *,
        caller_timeout: ToolCallerTimeout | None,
        timed_out: bool = False,
        rate_limited: bool = False,
        confirmed: bool = False,
        result_validation_error: str | None = None,
    ) -> None:
        event = tool_invocation_event(
            definition,
            call=call,
            input=args,
            output=output,
            latency_ms=latency_ms,
            langsmith_run_id=_current_langsmith_run_id(),
            timed_out=timed_out,
            rate_limited=rate_limited,
        ).model_copy(update={
            "confirmed": confirmed, "caller_timeout": caller_timeout, "result_validation_error": result_validation_error,
        })
        if (isinstance(call.origin, ModelToolOrigin) and call.origin.parent_call_id
                and self._retain_dispatch is not None and result_validation_error is None):
            ref = self._retain_dispatch(scope, definition.name, output)
            if ref is not None:
                event = event.model_copy(update={"output_ref": ref, "output": output.model_copy(update={"data": None})})
        if self.audit_sink is not None and audit_id is not None:
            self.audit_sink.finish_call(audit_id, event)
        record_tool_audit(event)
        logger.info(
            "Tool invocation completed",
            extra={"tool_invocation": event.model_dump(mode="json")},
        )
