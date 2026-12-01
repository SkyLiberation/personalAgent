from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field, replace
from threading import Lock
from time import perf_counter
from typing import Any

from personal_agent.capabilities.contracts.grants import AtomicCapabilityGrant, ProcedureNodeGrant
from personal_agent.governance.policy import PolicyEngine
from personal_agent.kernel.contracts.policy import (
    PolicyDecision,
    PolicyDecisionEvent,
    PolicyEvaluator,
    PolicyInput,
)
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.kernel.contracts.tool import (
    ToolArtifact,
    ToolDefinition,
    ToolError,
    ToolErrorKind,
    ToolInvocationEvent,
)
from personal_agent.kernel.contracts.tool_runtime import ToolAuditSink, ToolGatewayContext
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

_EXTERNAL_NETWORK_EFFECTS = frozenset({"external_network", "send_external"})
_TRANSIENT_EXCEPTIONS = (TimeoutError, ConnectionError, OSError)


def _classify_exception(exc: Exception) -> ToolErrorKind:
    if isinstance(exc, ToolError):
        return exc.kind
    if isinstance(exc, (ValueError, TypeError, KeyError)):
        return "invalid_param"
    if isinstance(exc, PermissionError):
        return "permission"
    if isinstance(exc, _TRANSIENT_EXCEPTIONS):
        return "transient"
    return "unrecoverable"


@dataclass(slots=True)
class InMemoryToolAuditSink:
    events: list[ToolInvocationEvent] = field(default_factory=list)

    def record(self, event: ToolInvocationEvent) -> None:
        self.events.append(event)


@dataclass(frozen=True, slots=True)
class _PolicyViolation:
    message: str
    kind: ToolErrorKind = "permission"


@dataclass(slots=True)
class _Dispatch:
    output: ToolArtifact
    attempts: int = 0
    timed_out: bool = False
    rate_limited: bool = False


class _TimedAttempt:
    def __init__(self, deadline: float) -> None:
        self._deadline = deadline
        self._lock = Lock()
        self._expired = False
        self.started = False

    def run(
        self, definition: ToolDefinition, arguments: Any, context: ToolGatewayContext,
    ) -> ToolArtifact | None:
        with self._lock:
            if self._expired or perf_counter() >= self._deadline:
                return None
            self.started = True
        return definition.execute(arguments, context)

    def expire(self) -> bool:
        with self._lock:
            self._expired = True
            return self.started


class ToolGateway:
    """Authorize and execute one already selected tool definition."""

    def __init__(
        self,
        audit_sink: ToolAuditSink | None = None,
        *,
        policy_engine: PolicyEvaluator | None = None,
        policy_decisions: PolicyDecisionRecorder | None = None,
        prompts: PromptCatalog = DEFAULT_PROMPTS,
        application_owned_tools: frozenset[str] = frozenset(),
    ) -> None:
        self._prompts = prompts
        self._application_owned_tools = application_owned_tools
        self.audit_sink = audit_sink
        self._policy = policy_engine or PolicyEngine(prompts=prompts)
        self._policy_decisions = policy_decisions or PolicyDecisionRecorder()
        self._rate_limiter = InMemoryRateLimiter()
        self._executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="tool-gateway")

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    def invoke(
        self,
        definition: ToolDefinition,
        args: dict[str, Any],
        context: ToolGatewayContext,
        *,
        grant: AtomicCapabilityGrant | ProcedureNodeGrant | None = None,
    ) -> dict[str, Any]:
        return self._invoke(definition, args, context, grant=grant, confirmed=False)

    def invoke_confirmed(
        self, definition: ToolDefinition, args: dict[str, Any], context: ToolGatewayContext,
    ) -> dict[str, Any]:
        """Dispatch a command already approved by the owning Application."""
        if definition.name not in self._application_owned_tools:
            raise PermissionError("tool has no application-owned approval binding")
        return self._invoke(definition, args, context, grant=None, confirmed=True)

    def _invoke(
        self, definition: ToolDefinition, args: dict[str, Any], context: ToolGatewayContext, *,
        grant: AtomicCapabilityGrant | ProcedureNodeGrant | None, confirmed: bool,
    ) -> dict[str, Any]:
        started = perf_counter()
        timeout = definition.governance.timeout_seconds
        if timeout is not None:
            deadline = started + timeout
            if context.deadline is not None:
                deadline = min(deadline, context.deadline)
            context = replace(context, deadline=deadline)
        violation = (
            self._validate_execution_grant(definition, args, context, grant)
            or self._validate_policy(definition, context, confirmed=confirmed)
            or self._validate_external_access(definition, args)
        )
        if violation is not None:
            dispatch = _Dispatch(tool_failure(violation.message, error_kind=violation.kind))
        else:
            try:
                arguments = definition.validate_arguments(args)
            except Exception as exc:
                dispatch = _Dispatch(tool_failure(str(exc)[:500], error_kind="invalid_param"))
            else:
                dispatch = self._dispatch(definition, arguments, context, confirmed=confirmed)

        output = dispatch.output
        validation_error = None
        if output.ok or (definition.result_contract.renders_failure_data and output.data is not None):
            try:
                definition.result_contract.validate(output.data)
            except Exception:
                validation_error = f"工具 {definition.name} 的返回结果不符合声明的契约。"
                output = tool_failure(validation_error, error_kind="invalid_result")

        self._record_invocation(
            definition, args, dispatch.output, context, (perf_counter() - started) * 1000,
            attempts=dispatch.attempts, timed_out=dispatch.timed_out,
            rate_limited=dispatch.rate_limited, confirmed=confirmed,
            result_validation_error=validation_error,
        )
        return output.model_dump(mode="json")

    def _dispatch(
        self, definition: ToolDefinition, arguments: Any, context: ToolGatewayContext, *,
        confirmed: bool,
    ) -> _Dispatch:
        governance = definition.governance
        attempts = 0
        provider_timed_out = False
        while True:
            remaining = None if context.deadline is None else context.deadline - perf_counter()
            if remaining is not None and remaining <= 0:
                return self._timeout(definition, attempts, in_progress=False)
            if self._is_rate_limited(definition, context):
                output = tool_failure(
                    self._prompts.render("tool_gateway.rate_limited", tool_name=definition.name),
                    error_kind="transient",
                )
                return _Dispatch(output, attempts, timed_out=provider_timed_out, rate_limited=True)

            try:
                if remaining is None:
                    attempts += 1
                    output = definition.execute(arguments, context)
                else:
                    pending = _TimedAttempt(context.deadline)
                    future = self._executor.submit(pending.run, definition, arguments, context)
                    done, _ = wait((future,), timeout=max(0.0, context.deadline - perf_counter()))
                    if not done:
                        in_progress = pending.expire()
                        future.cancel()
                        return self._timeout(definition, attempts + int(in_progress), in_progress=in_progress)
                    if future.cancelled():
                        return _Dispatch(
                            tool_failure("工具派发已取消。", error_kind="not_executed"), attempts,
                        )
                    attempts += int(pending.started)
                    output = future.result()
                    if output is None:
                        return self._timeout(definition, attempts, in_progress=False)
            except Exception as exc:
                provider_timed_out |= isinstance(exc, TimeoutError)
                output = tool_failure(str(exc)[:500], error_kind=_classify_exception(exc))

            if (
                output.ok or output.error_kind != "transient"
                or not governance.retry_safe or attempts > governance.max_retries
            ):
                return _Dispatch(output, attempts, timed_out=provider_timed_out)
            backoff = governance.retry_backoff_seconds * attempts
            if context.deadline is not None and perf_counter() + backoff >= context.deadline:
                return _Dispatch(output, attempts, timed_out=provider_timed_out)
            if backoff > 0:
                time.sleep(backoff)
            violation = self._validate_policy(definition, context, confirmed=confirmed)
            if violation is not None:
                return _Dispatch(tool_failure(violation.message, error_kind=violation.kind), attempts, provider_timed_out)

    def _timeout(
        self, definition: ToolDefinition, attempts: int, *, in_progress: bool,
    ) -> _Dispatch:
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
        return _Dispatch(output, attempts=attempts, timed_out=True)

    def _is_rate_limited(self, definition: ToolDefinition, context: ToolGatewayContext) -> bool:
        limit = definition.governance.rate_limit_per_minute
        if limit is None or limit <= 0:
            return False
        subject = context.execution_scope.principal.principal_id
        key = f"{definition.binding.operation_id}:{subject}"
        return not self._rate_limiter.allow(key, limit=limit)

    def _validate_policy(
        self,
        definition: ToolDefinition,
        context: ToolGatewayContext,
        *,
        confirmed: bool,
    ) -> _PolicyViolation | None:
        decision = self.policy_decision(
            definition, principal=context.execution_scope.principal,
            source_platform=context.source_platform, execution_mode=context.execution_mode,
            react_allowed_tools=context.react_allowed_tools,
            confirmed=confirmed,
        )
        self._record_policy_decision(definition, context, decision)
        if not decision.allowed:
            return _PolicyViolation(decision.reason, kind=decision.error_kind)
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
        context: ToolGatewayContext,
        latency_ms: float,
        *,
        attempts: int = 1,
        timed_out: bool = False,
        rate_limited: bool = False,
        confirmed: bool = False,
        result_validation_error: str | None = None,
    ) -> None:
        event = tool_invocation_event(
            definition,
            tool_call_id=context.tool_call_id,
            input=args,
            output=output,
            execution_mode=context.execution_mode,
            step_id=(
                context.execution_scope.logical_subgoal_id
                or context.execution_scope.task_id
            ),
            session_id=context.execution_scope.session_id,
            turn_id=context.execution_scope.turn_id,
            run_id=context.execution_scope.run_id,
            user_id=context.execution_scope.principal.principal_id,
            latency_ms=latency_ms,
            langsmith_run_id=_current_langsmith_run_id(),
            attempts=attempts,
            timed_out=timed_out,
            rate_limited=rate_limited,
        ).model_copy(update={"confirmed": confirmed, "result_validation_error": result_validation_error})
        if self.audit_sink is not None:
            self.audit_sink.record(event)
        record_tool_audit(event)
        logger.info(
            "Tool invocation completed",
            extra={"tool_invocation": event.model_dump(mode="json")},
        )
