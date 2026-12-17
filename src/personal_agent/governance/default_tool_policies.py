"""Built-in factories for the three independently selectable gateway policies."""

from personal_agent.kernel.contracts.tool import ToolArtifact, ToolDefinition, ToolGovernance
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext
from personal_agent.kernel.rate_limit import InMemoryRateLimiter

from .tool_policies import RateCheck, ToolPolicy


def timeout_policy() -> ToolPolicy:
    return ToolPolicy(timeout=lambda governance: governance.timeout_seconds)


def retry_policy() -> ToolPolicy:
    def delay(governance: ToolGovernance, attempts: int, output: ToolArtifact) -> float | None:
        if output.error_kind != "transient":
            return None
        return governance.retry_backoff_seconds * attempts

    return ToolPolicy(retry=delay)


def rate_policy() -> ToolPolicy:
    def create() -> RateCheck:
        limiter = InMemoryRateLimiter()

        def allow(definition: ToolDefinition, context: ToolGatewayContext) -> bool:
            limit = definition.governance.rate_limit_per_minute
            if limit is None or limit <= 0:
                return True
            subject = context.execution_scope.principal.principal_id
            return limiter.allow(f"{definition.binding.operation_id}:{subject}", limit=limit)

        return allow

    return ToolPolicy(rate=create)
