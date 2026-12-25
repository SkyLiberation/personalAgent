"""Unified policy engine.

Consolidates the governance decisions that used to be scattered across the tool
gateway and individual tools into one evaluator.

Rules are code-internal by default. A small set of programmable allow/deny
overrides (keyed by user / source / tool / scope) can be supplied at
construction so deployments can pin authorization without an external config
file or env parsing.
"""

from __future__ import annotations


import logging
from dataclasses import dataclass, field
from typing import Literal

from personal_agent.governance.policy.invariants import react_autonomy_blocked
from personal_agent.kernel.contracts.policy import PolicyDecision, PolicyInput

POLICY_AGENT_CONFIRMATION_TEXT = 'Agent {agent_id} is a high-risk delegation and requires user confirmation before execution.'


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PolicyRules:
    """Programmable allow/deny overrides layered on top of code defaults.

    Each set holds opaque match keys. ``deny_*`` wins over ``allow_*``; an empty
    rule set means "defer entirely to the built-in defaults" (current behavior).
    """

    deny_users: frozenset[str] = field(default_factory=frozenset)
    allow_users: frozenset[str] = field(default_factory=frozenset)
    deny_sources: frozenset[str] = field(default_factory=frozenset)
    allow_sources: frozenset[str] = field(default_factory=frozenset)
    # 显式封禁的工具名。
    deny_tools: frozenset[str] = field(default_factory=frozenset)
    # 显式封禁的权限域（如 "ops:worker"）。
    deny_scopes: frozenset[str] = field(default_factory=frozenset)
    # 保留部署配置字段；现行调用确认由请求的 requires_confirmation 决定。
    require_confirmation_for_high_risk: bool = True

class PolicyEngine:
    """Evaluate a ``PolicyInput`` into a ``PolicyDecision``.

    Evaluation order (first decisive verdict wins):

    1. Explicit deny overrides (user / source / tool / scope).
    2. ReAct autonomy guard — block high-risk / side-effecting tools.
    3. Call confirmation gate — unconfirmed calls marked as requiring confirmation pause.
    4. Default allow.
    """

    def __init__(self, rules: PolicyRules | None = None) -> None:
        self._rules = rules or PolicyRules()

    @property
    def rules(self) -> PolicyRules:
        return self._rules

    def evaluate(self, request: PolicyInput) -> PolicyDecision:
        override = self._evaluate_overrides(request)
        if override is not None:
            return override

        if request.action == "tool_call":
            return self._evaluate_tool(request)
        if request.action == "agent_call":
            return self._evaluate_call(request, kind="agent")
        if request.action == "entry_access":
            return self._evaluate_entry(request)
        return PolicyDecision.allow(rule="default.unknown_action")

    # -- override layer -----------------------------------------------------

    def _evaluate_overrides(self, request: PolicyInput) -> PolicyDecision | None:
        rules = self._rules
        if request.principal_id in rules.deny_users:
            return PolicyDecision.deny(
                'Policy prohibits user {user_id} from performing this action.'.format(user_id=request.principal_id),
                rule="override.deny_user",
            )
        if request.source_platform and request.source_platform in rules.deny_sources:
            return PolicyDecision.deny(
                'Policy prohibits entry source {source}.'.format(source=request.source_platform),
                rule="override.deny_source",
            )
        if request.tool_name and request.tool_name in rules.deny_tools:
            return PolicyDecision.deny(
                'Policy prohibits calling tool {tool_name}.'.format(tool_name=request.tool_name),
                rule="override.deny_tool",
            )
        if request.permission_scope and request.permission_scope in rules.deny_scopes:
            return PolicyDecision.deny(
                'Policy prohibits permission scope {scope}.'.format(scope=request.permission_scope),
                rule="override.deny_scope",
            )
        return None

    # -- tool decisions -----------------------------------------------------

    def _evaluate_tool(self, request: PolicyInput) -> PolicyDecision:
        if request.execution_mode == "react":
            react_block = self._evaluate_react_guard(request)
            if react_block is not None:
                return react_block

        return self._evaluate_call(request, kind="tool")

    def _evaluate_call(
        self, request: PolicyInput, *, kind: Literal["tool", "agent"]
    ) -> PolicyDecision:
        if not request.requires_confirmation:
            return PolicyDecision.allow(rule=f"{kind}.default")
        if request.confirmed:
            return PolicyDecision.allow(rule=f"{kind}.high_risk_confirmed")
        if kind == "tool":
            reason = 'Deployment policy requires your approval before running {tool_name}.'.format(tool_name=request.tool_name)
        else:
            reason = POLICY_AGENT_CONFIRMATION_TEXT.format(agent_id=request.tool_name)
        return PolicyDecision.confirm(reason, rule=f"{kind}.high_risk_confirmation")

    def _evaluate_react_guard(self, request: PolicyInput) -> PolicyDecision | None:
        if request.tool_name and request.tool_name not in request.react_allowed_tools:
            return PolicyDecision.deny(
                'Tool {tool_name} is not in the current ReAct allowlist.'.format(tool_name=request.tool_name),
                rule="react.not_allowed",
            )
        if react_autonomy_blocked(
            risk_level=request.risk_level,
            requires_confirmation=request.requires_confirmation,
            side_effects=request.side_effects,
        ):
            return PolicyDecision.deny(
                'Tool {tool_name} cannot be called during autonomous ReAct execution.'.format(tool_name=request.tool_name),
                rule="react.blocked_side_effect",
            )
        return None


    # -- entry decisions ----------------------------------------------------

    def _evaluate_entry(self, request: PolicyInput) -> PolicyDecision:
        rules = self._rules
        if rules.allow_sources and request.source_platform not in rules.allow_sources:
            return PolicyDecision.deny(
                'Entry source {source} is not in the allowlist.'.format(source=request.source_platform),
                rule="entry.source_not_allowed",
            )
        if rules.allow_users and request.principal_id not in rules.allow_users:
            return PolicyDecision.deny(
                'User {user_id} is not in the allowlist.'.format(user_id=request.principal_id),
                rule="entry.user_not_allowed",
            )
        return PolicyDecision.allow(rule="entry.default")


__all__ = ["PolicyEngine", "PolicyRules"]
