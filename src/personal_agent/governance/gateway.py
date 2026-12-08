from __future__ import annotations

import logging
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from itertools import count
from time import perf_counter
from typing import Any

from personal_agent.capabilities.contracts.grants import AtomicCapabilityGrant, ProcedureNodeGrant
from personal_agent.governance.policy import PolicyEngine
from personal_agent.capabilities.contracts.interaction import InteractionToolCallValidation
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.governance.tool_attempt import ToolAttempt
from personal_agent.kernel.contracts.policy import (
    PolicyDecision,
    PolicyDecisionEvent,
    PolicyEvaluator,
    PolicyInput,
)
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.kernel.contracts.tool import (
    ToolArtifact,
    ToolAuditCall,
    ToolCallerTimeout,
    ToolDefinition,
    ToolErrorKind,
    ToolExecutionAttempt,
    ToolInvocationEvent,
)
from personal_agent.kernel.contracts.tool_runtime import ApprovedToolDispatch, ToolAuditSink, ToolGatewayContext
from personal_agent.kernel.observability import (
    _current_langsmith_run_id,
    PolicyDecisionRecorder,
    record_tool_audit,
)
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS
from personal_agent.kernel.rate_limit import InMemoryRateLimiter
from personal_agent.tools.base import tool_failure, tool_invocation_event, url_allowed

logger = logging.getLogger(__name__)


def _report_late_failure(future: Future) -> None:
    if not future.cancelled() and (error := future.exception()) is not None:
        logger.error("late tool attempt failed to settle (%s)", type(error).__name__)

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


@dataclass(slots=True)
class _Dispatch:
    output: ToolArtifact
    timed_out: bool = False
    rate_limited: bool = False
    caller_timeout: ToolCallerTimeout | None = None


class ToolGateway:
    """Authorize and execute one already selected tool definition."""

    def __init__(
        self,
        audit_sink: ToolAuditSink | None = None,
        *,
        policy_engine: PolicyEvaluator | None = None,
        policy_decisions: PolicyDecisionRecorder | None = None,
        prompts: PromptCatalog = DEFAULT_PROMPTS,
        authorize_dispatch: Callable[[ToolDefinition, dict[str, Any], ToolGatewayContext], bool] | None = None,
    ) -> None:
        self._prompts = prompts
        self._authorize_dispatch = authorize_dispatch
        self.audit_sink = audit_sink
        self._policy = policy_engine or PolicyEngine(prompts=prompts)
        self._policy_decisions = policy_decisions or PolicyDecisionRecorder()
        self._rate_limiter = InMemoryRateLimiter()
        self._executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="tool-gateway")
        self._entry_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tool-audit-entry")

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)
        self._entry_writer.shutdown(wait=False)

    def invoke(
        self,
        definition: ToolDefinition,
        args: dict[str, Any],
        context: ToolGatewayContext,
        *,
        grant: AtomicCapabilityGrant | ProcedureNodeGrant | None = None,
        approval: ApprovedToolDispatch | None = None,
    ) -> dict[str, Any]:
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
        timeout = definition.governance.timeout_seconds
        if timeout is not None:
            deadline = started + timeout
            if context.deadline is not None:
                deadline = min(deadline, context.deadline)
            context = replace(context, deadline=deadline)
        scope = context.execution_scope
        call = ToolAuditCall(
            tool_name=definition.name, binding=definition.binding, tool_call_id=context.tool_call_id,
            origin=context.origin, user_id=scope.principal.principal_id, session_id=scope.session_id,
            turn_id=scope.turn_id, run_id=scope.run_id, execution_mode=context.execution_mode,
        )
        audit_id = self.audit_sink.begin_call(call) if self.audit_sink is not None else None
        violation = (
            approval_error or self._validate_execution_grant(definition, args, context, grant)
            or self._validate_dispatch_permissions(
                definition, args, context, confirmed=confirmed, record_allowed=True,
            )
        )
        if violation is not None:
            dispatch = _Dispatch(tool_failure(violation.message, error_kind=violation.kind))
        else:
            try:
                arguments = definition.validate_arguments(args)
            except Exception as exc:
                dispatch = _Dispatch(tool_failure(str(exc)[:500], error_kind="invalid_param"))
            else:
                dispatch = self._dispatch(definition, arguments, context, audit_id=audit_id, confirmed=confirmed)

        output = dispatch.output
        validation_error = None
        if output.ok or (definition.result_contract.renders_failure_data and output.data is not None):
            try:
                definition.result_contract.validate(output.data)
            except Exception:
                validation_error = f"工具 {definition.name} 的返回结果不符合声明的契约。"
                output = tool_failure(validation_error, error_kind="invalid_result")

        self._record_invocation(
            definition, args, dispatch.output, call, audit_id, (perf_counter() - started) * 1000,
            timed_out=dispatch.timed_out, caller_timeout=dispatch.caller_timeout,
            rate_limited=dispatch.rate_limited, confirmed=confirmed,
            result_validation_error=validation_error,
        )
        return output.model_dump(mode="json")

    def _dispatch(
        self, definition: ToolDefinition, arguments: Any, context: ToolGatewayContext, *,
        audit_id: int | None, confirmed: bool,
    ) -> _Dispatch:
        governance = definition.governance
        attempts = 0
        provider_timed_out = False
        while True:
            remaining = None if context.deadline is None else context.deadline - perf_counter()
            if remaining is not None and remaining <= 0:
                return self._timeout(definition, attempts, ToolCallerTimeout(attempt_id=None, stopped_at=datetime.now(UTC)))
            if self._is_rate_limited(definition, context):
                output = tool_failure(
                    self._prompts.render("tool_gateway.rate_limited", tool_name=definition.name),
                    error_kind="transient",
                )
                return _Dispatch(output, timed_out=provider_timed_out, rate_limited=True)

            attempt = ToolAttempt(self.audit_sink, audit_id, self._entry_writer)
            if remaining is None:
                output = attempt.run(definition, arguments, context)
            else:
                try:
                    future = self._executor.submit(attempt.run, definition, arguments, context)
                except RuntimeError:
                    return _Dispatch(tool_failure("工具派发已关闭。", error_kind="not_executed"))
                if not attempt.completed_by(future, context.deadline):
                    timeout = attempt.stop_waiting()
                    if not future.cancel():
                        future.add_done_callback(_report_late_failure)
                    return self._timeout(definition, attempts + int(timeout.attempt_id is not None), timeout)
                if future.cancelled():
                    return _Dispatch(tool_failure("工具派发已取消。", error_kind="not_executed"))
                output = future.result()
            if output is None:
                return self._timeout(definition, attempts, attempt.stop_waiting())
            attempts += 1
            provider_timed_out |= attempt.provider_timed_out
            if (
                output.ok or output.error_kind != "transient"
                or confirmed or not governance.retry_safe or attempts > governance.max_retries
            ):
                return _Dispatch(output, timed_out=provider_timed_out)
            backoff = governance.retry_backoff_seconds * attempts
            if context.deadline is not None and perf_counter() + backoff >= context.deadline:
                return _Dispatch(output, timed_out=provider_timed_out)
            if backoff > 0:
                time.sleep(backoff)
            violation = self._validate_policy(definition, context, confirmed=confirmed)
            if violation is not None:
                return _Dispatch(tool_failure(violation.message, error_kind=violation.kind), timed_out=provider_timed_out)

    def _timeout(
        self, definition: ToolDefinition, attempts: int, timeout: ToolCallerTimeout,
    ) -> _Dispatch:
        in_progress = timeout.attempt_id is not None
        kind: ToolErrorKind = "transient"
        if attempts == 0:
            kind = "not_executed"
        elif in_progress and definition.governance.business_effect != "read":
            kind = "unknown"
        output = tool_failure(
            self._prompts.render(
                "tool_gateway.timed_out", tool_name=definition.name,
                seconds=definition.governance.timeout_seconds,
            ),
            error_kind=kind,
        )
        if in_progress:
            output = output.model_copy(update={"dispatch_settled": False})
        return _Dispatch(output, timed_out=True, caller_timeout=timeout)

    def _is_rate_limited(self, definition: ToolDefinition, context: ToolGatewayContext) -> bool:
        limit = definition.governance.rate_limit_per_minute
        if limit is None or limit <= 0:
            return False
        subject = context.execution_scope.principal.principal_id
        key = f"{definition.binding.operation_id}:{subject}"
        return not self._rate_limiter.allow(key, limit=limit)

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
        if self.audit_sink is not None and audit_id is not None:
            self.audit_sink.finish_call(audit_id, event)
        record_tool_audit(event)
        logger.info(
            "Tool invocation completed",
            extra={"tool_invocation": event.model_dump(mode="json")},
        )
