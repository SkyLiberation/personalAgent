"""Single-run external delegation with durable submission reconciliation."""

from __future__ import annotations

import logging

from personal_agent.agents import AgentGateway
from personal_agent.capabilities.contracts.grants import (
    DelegationGrant,
    GrantDependencySet,
)
from personal_agent.kernel.contracts.agent import (
    AgentCapacityUnavailable,
    AgentSubmissionOutcomeUnknown,
    AgentTask,
    ChildAgentRunRecord,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.resource import (
    OperationScope,
    ResourceSelector,
)
from personal_agent.orchestration.agent_roles import AgentRoles
from personal_agent.orchestration.plugin_api import Plugin
from personal_agent.plugins.subagent.subagent.contracts import (
    ActivationResult,
    ChildActivation,
    gateway_context,
    unstarted_result,
)
from personal_agent.plugins.subagent.subagent.provider import (
    Attempt,
    Capabilities,
    SubagentProvider,
)

_PROVIDER_TERMINAL = {
    "completed": "succeeded",
    "completed_degraded": "succeeded",
    "failed": "failed",
    "cancelled": "cancelled",
    "timed_out": "timed_out",
    "blocked_approval": "blocked",
}
_LOGGER = logging.getLogger(__name__)


def external_provider(gateway: AgentGateway, roles: AgentRoles) -> SubagentProvider:
    profiles = {profile.agent_id: profile for profile in gateway.profiles()}
    offers = {}
    for root in roles.roots.values():
        if "delegation" in root.plugins:
            names = root.external_agents if root.external_agents is not None else tuple(profiles)
            offers[root.id] = tuple(profiles[name] for name in names if name in profiles)

    def advance(attempt: Attempt) -> ActivationResult | None:
        activation = attempt.lease.activation
        try:
            return _advance(gateway, activation, closed=attempt.closed, expired=attempt.expired)
        except PermissionError:
            raise
        except AgentSubmissionOutcomeUnknown:
            return ActivationResult(status="unknown", summary="外部任务提交结果未确认，未取得提供方任务标识。")
        except AgentCapacityUnavailable:
            return None
        except Exception:
            _LOGGER.exception("External activation %s could not advance", activation.id)
            if attempt.expired:
                return ActivationResult(status="unknown", summary="期限届满，未能核实外部任务的最终状态。")
            return None

    return SubagentProvider("external", Capabilities(), offers, advance)


def _advance(
    gateway: AgentGateway, activation: ChildActivation, *, closed: bool, expired: bool
) -> ActivationResult | None:
    context = gateway_context(activation)
    run = gateway.find_submission(activation.id)
    if run is not None and (terminal := _provider_result(run)) is not None:
        return terminal
    if (closed or expired) and run is None:
        return unstarted_result(closed=closed)
    if closed or expired:
        if run is None or not run.projection.external_task_id:
            raise AgentSubmissionOutcomeUnknown("provider submission has no confirmed task id")
        if expired:
            run = gateway.timeout(activation.id, context)
        else:
            run = gateway.cancel(activation.id, context)
    elif run is None or not run.projection.external_task_id:
        run = gateway.submit(
            activation.profile,
            AgentTask(task_text=activation.message),
            context,
            _delegation_grant(activation),
            submission_key=activation.id,
            agent_run_id=activation.id,
        )
    else:
        run = gateway.poll(activation.id, context)
    terminal = _provider_result(run)
    if terminal is None and expired:
        return ActivationResult(status="unknown", summary="期限届满，未能核实外部任务已停止。")
    return terminal


def _delegation_grant(activation: ChildActivation) -> DelegationGrant:
    if activation.session.agent_binding_ref is None:
        raise PermissionError("未绑定外部成员。")
    digest = canonical_digest(activation)
    return DelegationGrant(
        request_id=activation.parent.turn_id,
        action_ref=activation.action_id,
        authorization_digest=digest,
        execution_command_digest=digest,
        granted_resource_selector=ResourceSelector(),
        granted_operation_scope=OperationScope(
            operations=frozenset({"delegate"}),
            side_effect_class="external_network",
        ),
        granted_data_egress="content",
        granted_credential_mode="provider_managed",
        retry_family_id=activation.id,
        dependency_set=GrantDependencySet(
            task_revision=1,
            goal_definition_fingerprint=digest,
            action_fingerprint=digest,
            capability_definition_revision=1,
            authority_revision=1,
            policy_bundle_hash="deferred-agent-v1",
        ),
        expires_at=activation.deadline,
        agent_binding_ref=activation.session.agent_binding_ref,
        bounded_sub_goal=activation.message,
        token_budget=1,
        cost_budget=0,
        time_budget_seconds=activation.time_budget_seconds,
        completion_contract="return deferred result and artifact references to parent",
    )


def _provider_result(run: ChildAgentRunRecord) -> ActivationResult | None:
    status = _PROVIDER_TERMINAL.get(run.projection.status)
    if status is None:
        return None
    return ActivationResult(
        status=status,
        summary=(run.projection.error or "")[:24_000],
        resource_refs=tuple(item.artifact_ref for item in run.artifact_index.artifacts),
    )


PLUGIN = Plugin(host_services=(external_provider,))
