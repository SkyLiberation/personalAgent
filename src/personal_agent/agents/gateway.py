from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace
from types import MappingProxyType
from threading import RLock
from typing import Protocol

from pydantic import TypeAdapter

from personal_agent.kernel.contracts.tool import PluginName
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.policy import PolicyDecision, PolicyEvaluator, PolicyInput
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.capabilities.contracts.grants import DelegationGrant
from personal_agent.kernel.contracts.agent import (
    AgentAdapter,
    AgentArtifact,
    AgentCapacityUnavailable,
    AgentSubmissionOutcomeUnknown,
    CAPACITY_OCCUPYING_AGENT_RUN_STATUSES,
    ChildAgentArtifactIndex,
    ChildAgentRunRecord,
    ChildAgentRunDefinition,
    ChildAgentRunProjection,
    ReservedAgentSubmission,
    SubagentProfile,
    ChildAgentRunEvent,
    AgentGatewayContext,
    ChildAgentRunOutcome,
    AgentTask,
    new_agent_event_id,
    new_agent_run_id,
)

_AGENT_ID = TypeAdapter(PluginName)
_DEFINITION = TypeAdapter(ChildAgentRunDefinition)
_TERMINAL_STATUSES = {"cancelled", "completed", "completed_degraded", "failed", "timed_out"}


class AgentRunStorePort(Protocol):
    def reserve_submission(
        self,
        *,
        submission_key: str,
        definition_digest: str,
        definition: ChildAgentRunDefinition,
        max_active_runs: int | None = None,
    ) -> ReservedAgentSubmission | None: ...

    def commit_submission(
        self,
        *,
        submission_key: str,
        definition_digest: str,
        run: ChildAgentRunRecord,
    ) -> ChildAgentRunRecord: ...

    def put(
        self, run: ChildAgentRunRecord, *, expected: ChildAgentRunRecord,
    ) -> ChildAgentRunRecord: ...

    def get(self, agent_run_id: str) -> ChildAgentRunRecord | None: ...

    def get_by_submission_key(self, submission_key: str) -> ChildAgentRunRecord | None: ...

    def list(
        self,
        *,
        run_id: str | None = None,
        agent_id: str | None = None,
    ) -> tuple[ChildAgentRunRecord, ...]: ...


class InMemoryAgentRunStore:
    def __init__(self) -> None:
        self._runs: dict[str, ChildAgentRunRecord] = {}
        self._submission_keys: dict[str, tuple[str, str]] = {}
        self._lock = RLock()

    def reserve_submission(
        self,
        *,
        submission_key: str,
        definition_digest: str,
        definition: ChildAgentRunDefinition,
        max_active_runs: int | None = None,
    ) -> ReservedAgentSubmission | None:
        with self._lock:
            existing = self._submission_keys.get(submission_key)
            if existing is not None:
                agent_run_id, existing_digest = existing
                if existing_digest != definition_digest:
                    raise RuntimeError(
                        "submission_key is bound to a different definition"
                    )
                return ReservedAgentSubmission(
                    self._runs[agent_run_id],
                    created=False,
                )
            if max_active_runs is not None:
                active_count = sum(
                    run.definition.agent_id == definition.agent_id
                    and run.projection.status
                    in CAPACITY_OCCUPYING_AGENT_RUN_STATUSES
                    for run in self._runs.values()
                )
                if active_count >= max_active_runs:
                    return None
            run = ChildAgentRunRecord(
                definition=definition,
                projection=ChildAgentRunProjection(
                    agent_run_id=definition.agent_run_id,
                    status="created",
                ),
                artifact_index=ChildAgentArtifactIndex(
                    agent_run_id=definition.agent_run_id
                ),
            )
            self._runs[definition.agent_run_id] = run
            self._submission_keys[submission_key] = (
                definition.agent_run_id,
                definition_digest,
            )
            return ReservedAgentSubmission(run, created=True)

    def commit_submission(
        self,
        *,
        submission_key: str,
        definition_digest: str,
        run: ChildAgentRunRecord,
    ) -> ChildAgentRunRecord:
        with self._lock:
            reservation = self.reserve_submission(
                submission_key=submission_key,
                definition_digest=definition_digest,
                definition=run.definition,
            )
            if reservation is None:
                raise RuntimeError("unbounded submission reservation was rejected")
            if reservation.run.projection.status != "created":
                if reservation.run.projection.external_task_id != run.projection.external_task_id:
                    raise RuntimeError("provider returned conflicting task bindings")
                return reservation.run
            canonical = replace(run, definition=reservation.run.definition)
            return self.put(canonical, expected=reservation.run)

    def put(
        self, run: ChildAgentRunRecord, *, expected: ChildAgentRunRecord,
    ) -> ChildAgentRunRecord:
        with self._lock:
            agent_run_id = run.definition.agent_run_id
            current = self._runs[agent_run_id]
            if current != expected:
                return current
            self._runs[agent_run_id] = run
            return run

    def get(self, agent_run_id: str) -> ChildAgentRunRecord | None:
        with self._lock:
            return self._runs.get(agent_run_id)

    def get_by_submission_key(self, submission_key: str) -> ChildAgentRunRecord | None:
        with self._lock:
            binding = self._submission_keys.get(submission_key)
            return self._runs.get(binding[0]) if binding is not None else None

    def list(self, *, run_id: str | None = None, agent_id: str | None = None) -> tuple[ChildAgentRunRecord, ...]:
        with self._lock:
            runs = list(self._runs.values())
            if run_id is not None:
                runs = [
                    run
                    for run in runs
                    if run_id in (run.definition.context.execution_scope.turn_id,
                                  run.definition.context.execution_scope.run_id)
                ]
            if agent_id is not None:
                runs = [run for run in runs if run.definition.agent_id == agent_id]
            return tuple(runs)


@dataclass(frozen=True, slots=True)
class ExternalAgent:
    """A deployment declaration. Disabled providers do not construct an adapter."""

    agent_id: str
    adapter: AgentAdapter | None = None

    def __post_init__(self) -> None:
        if _AGENT_ID.validate_python(self.agent_id, strict=True) == "local":
            raise ValueError("外部 Agent 身份无效")
        if self.adapter is not None:
            profile = self.adapter.profile
            if profile.agent_id != self.agent_id or profile.protocol == "local":
                raise ValueError("外部 Agent 声明与适配器不一致")


class AgentGateway:
    def __init__(
        self,
        *,
        policy_engine: PolicyEvaluator,
        store: AgentRunStorePort,
        providers: list[ExternalAgent],
    ) -> None:
        self._policy_engine = policy_engine
        self._store = store
        agents = {item.agent_id: item.adapter for item in providers}
        if len(agents) != len(providers):
            raise ValueError("重复的外部 Agent 身份")
        self._adapters = MappingProxyType(agents)

    @property
    def agent_ids(self) -> tuple[str, ...]:
        return tuple(self._adapters)

    def profiles(self) -> tuple[SubagentProfile, ...]:
        return tuple(adapter.profile for adapter in self._adapters.values() if adapter is not None)

    def profile(self, agent_id: str) -> SubagentProfile | None:
        adapter = self._adapters.get(agent_id)
        return adapter.profile if adapter is not None else None

    def authorize_profile(
        self, profile: SubagentProfile, context: AgentGatewayContext,
    ) -> None:
        self._authorize(profile, context, execution_mode="deterministic")

    def find_submission(self, submission_key: str) -> ChildAgentRunRecord | None:
        return self._store.get_by_submission_key(submission_key)

    def invoke(
        self,
        agent_id: str,
        task: AgentTask,
        context: AgentGatewayContext,
        grant: DelegationGrant,
        *,
        submission_key: str,
    ) -> ChildAgentRunOutcome:
        adapter = self._adapter(agent_id)
        self._authorize_grant(adapter.profile, context, grant)
        self._authorize(adapter.profile, context, execution_mode="deterministic")
        definition = self._new_definition(
            profile=adapter.profile,
            task=task,
            context=context,
            grant=grant,
            submission_key=submission_key,
        )
        definition_digest = _definition_digest(definition)
        reservation = self._store.reserve_submission(
            submission_key=submission_key,
            definition_digest=definition_digest,
            definition=definition,
        )
        if reservation is None:
            raise RuntimeError("unbounded synchronous reservation was rejected")
        if not reservation.created:
            stored = reservation.run
            if stored.projection.status == "completed":
                return ChildAgentRunOutcome(
                    run=stored,
                    output_text=str(
                        stored.projection.result.get("_gateway_output_text", "")
                    ),
                    metadata=dict(
                        stored.projection.result.get("_gateway_metadata", {})
                    ),
                )
            raise AgentSubmissionOutcomeUnknown(
                "reserved synchronous child invocation has no committed result; "
                "retrying could duplicate provider work"
            )
        try:
            result = adapter.invoke(task, context)
        except Exception as exc:
            raise AgentSubmissionOutcomeUnknown(
                "synchronous child invocation outcome is unknown and cannot be retried"
            ) from exc
        canonical = _canonicalize_run(reservation.run, result.run)
        run = self._append_event(
            canonical,
            "completed",
            {"status": canonical.projection.status},
        )
        run = replace(
            run,
            projection=replace(
                run.projection,
                result={
                    **run.projection.result,
                    "_gateway_output_text": result.output_text,
                    "_gateway_metadata": result.metadata,
                },
            ),
            artifact_index=ChildAgentArtifactIndex(
                agent_run_id=run.definition.agent_run_id,
                artifacts=tuple(
                    _unverified(artifact) for artifact in run.artifact_index.artifacts
                ),
            ),
        )
        run = self._store.commit_submission(
            submission_key=submission_key,
            definition_digest=definition_digest,
            run=run,
        )
        return ChildAgentRunOutcome(
            run=run,
            output_text=result.output_text,
            metadata=result.metadata,
        )

    def submit(
        self,
        agent_id: str,
        task: AgentTask,
        context: AgentGatewayContext,
        grant: DelegationGrant,
        *,
        submission_key: str,
        agent_run_id: str | None = None,
    ) -> ChildAgentRunRecord:
        adapter = self._adapter(agent_id)
        self._authorize_grant(adapter.profile, context, grant)
        self._authorize(adapter.profile, context, execution_mode="deterministic")
        definition = self._new_definition(
            profile=adapter.profile,
            task=task,
            context=context,
            submission_key=submission_key,
            grant=grant,
            agent_run_id=agent_run_id,
        )
        definition_digest = _definition_digest(definition)
        reservation = self._store.reserve_submission(
            submission_key=submission_key,
            definition_digest=definition_digest,
            definition=definition,
            max_active_runs=adapter.profile.governance.max_concurrent_runs,
        )
        if reservation is None:
            raise AgentCapacityUnavailable(
                f"agent {agent_id!r} has no available provider execution slot"
            )
        if not reservation.created:
            if reservation.run.projection.external_task_id:
                return reservation.run
            lookup = getattr(adapter, "lookup_submission", None)
            reconciled = (
                lookup(submission_key, task, context)
                if callable(lookup)
                else None
            )
            if reconciled is None:
                raise AgentSubmissionOutcomeUnknown(
                    "reserved child submission has no provider binding and the provider "
                    "cannot reconcile its stable submission key"
                )
            return self._commit_reconciled(
                reservation.run,
                reconciled,
                submission_key=submission_key,
                definition_digest=definition_digest,
            )
        try:
            submitted = adapter.submit(task, context, submission_key=submission_key)
        except Exception as exc:
            raise AgentSubmissionOutcomeUnknown(
                "provider submit outcome is unknown; retry requires lookup_submission"
            ) from exc
        return self._commit_reconciled(
            reservation.run,
            submitted,
            submission_key=submission_key,
            definition_digest=definition_digest,
        )

    def _commit_reconciled(
        self,
        reserved: ChildAgentRunRecord,
        submitted: ChildAgentRunRecord,
        *,
        submission_key: str,
        definition_digest: str,
    ) -> ChildAgentRunRecord:
        if not submitted.projection.external_task_id:
            raise AgentSubmissionOutcomeUnknown(
                "provider submission did not return a canonical provider task id"
            )
        run = _canonicalize_run(reserved, submitted)
        run = self._append_event(
            run,
            "submitted",
            {
                "status": run.projection.status,
                "submission_key": submission_key,
                "provider_task_id": run.projection.external_task_id,
            },
        )
        return self._store.commit_submission(
            submission_key=submission_key,
            definition_digest=definition_digest,
            run=run,
        )

    @staticmethod
    def _new_definition(
        *,
        profile: SubagentProfile,
        task: AgentTask,
        context: AgentGatewayContext,
        grant: DelegationGrant,
        submission_key: str,
        agent_run_id: str | None = None,
    ) -> ChildAgentRunDefinition:
        return ChildAgentRunDefinition(
            agent_run_id=agent_run_id or new_agent_run_id(),
            agent_id=profile.agent_id,
            agent_binding_ref=profile.binding_ref,
            task=task,
            context=context,
            submission_key=submission_key,
            authorization_digest=grant.authorization_digest,
            execution_command_digest=grant.execution_command_digest,
        )

    def poll(self, agent_run_id: str, context: AgentGatewayContext) -> ChildAgentRunRecord:
        stored = self._require_run(agent_run_id)
        self._authorize_context(stored, context)
        adapter = self._bound_adapter(stored.definition, context)
        if stored.projection.status in _TERMINAL_STATUSES:
            return stored
        run = adapter.poll(stored, context)
        return self._store.put(_unverified_artifacts(_merge_events(stored, run)), expected=stored)

    def cancel(self, agent_run_id: str, context: AgentGatewayContext) -> ChildAgentRunRecord:
        stored = self._require_run(agent_run_id)
        self._authorize_context(stored, context)
        if stored.projection.status in _TERMINAL_STATUSES:
            return stored
        adapter = self._bound_adapter(stored.definition, context)
        run = adapter.cancel(stored, context)
        run = self._append_event(
            _merge_events(stored, run),
            "cancelled" if run.projection.status == "cancelled" else "status_changed",
            {"status": run.projection.status},
        )
        return self._store.put(run, expected=stored)

    def timeout(
        self,
        agent_run_id: str,
        context: AgentGatewayContext,
    ) -> ChildAgentRunRecord:
        """Cancel provider work while preserving budget expiry as the cause."""

        stored = self._require_run(agent_run_id)
        self._authorize_context(stored, context)
        if stored.projection.status in _TERMINAL_STATUSES:
            return stored
        adapter = self._bound_adapter(stored.definition, context)
        refreshed = _merge_events(stored, adapter.cancel(stored, context))
        if refreshed.projection.status != "cancelled":
            return self._store.put(_unverified_artifacts(refreshed), expected=stored)
        timed_out = replace(
            refreshed,
            projection=replace(
                refreshed.projection,
                status="timed_out",
                error="child Agent exceeded its delegated time budget",
            ),
        )
        timed_out = self._append_event(
            timed_out,
            "timed_out",
            {"status": "timed_out", "provider_status": refreshed.projection.status},
        )
        return self._store.put(_unverified_artifacts(timed_out), expected=stored)

    def stream(self, agent_run_id: str, context: AgentGatewayContext) -> Iterator[ChildAgentRunEvent]:
        stored = self._require_run(agent_run_id)
        self._authorize_context(stored, context)
        adapter = self._bound_adapter(stored.definition, context)
        for event in adapter.stream(stored, context):
            current = self._store.get(agent_run_id) or stored
            self._store.put(replace(current, events=(*current.events, event)), expected=current)
            yield event

    def get_run(self, agent_run_id: str) -> ChildAgentRunRecord | None:
        return self._store.get(agent_run_id)

    def list_runs(self, *, run_id: str | None = None, agent_id: str | None = None) -> tuple[ChildAgentRunRecord, ...]:
        return self._store.list(run_id=run_id, agent_id=agent_id)

    def _bound_adapter(self, definition: ChildAgentRunDefinition, context: AgentGatewayContext) -> AgentAdapter:
        adapter = self._adapters.get(definition.agent_id)
        if adapter is None or adapter.profile.binding_ref != definition.agent_binding_ref:
            raise PermissionError("原任务的外部提供方绑定已失效")
        self._authorize(adapter.profile, context, execution_mode="deterministic")
        return adapter

    def _adapter(self, agent_id: str) -> AgentAdapter:
        adapter = self._adapters.get(agent_id)
        if adapter is None:
            raise KeyError(f"Unknown agent_id={agent_id!r}.")
        return adapter

    def _require_run(self, agent_run_id: str) -> ChildAgentRunRecord:
        run = self._store.get(agent_run_id)
        if run is None:
            raise KeyError(f"Unknown agent_run_id={agent_run_id!r}.")
        return run

    @staticmethod
    def _authorize_context(run: ChildAgentRunRecord, context: AgentGatewayContext) -> None:
        owner = run.definition.context
        if owner.execution_scope != context.execution_scope:
            raise PermissionError("child agent run belongs to a different parent scope")

    def _authorize(
        self,
        definition: SubagentProfile,
        context: AgentGatewayContext,
        *,
        execution_mode: str,
    ) -> None:
        decision = self._policy_decision(
            definition, principal=context.execution_scope.principal,
            source_platform=context.source_platform, execution_mode=execution_mode,
            confirmed=context.confirmed,
        )
        if not decision.allowed:
            raise PermissionError(decision.reason or f"Agent {definition.agent_id} is not allowed.")

    def _policy_decision(
        self,
        definition: SubagentProfile,
        *,
        principal: AuthenticatedPrincipal,
        source_platform: str | None,
        execution_mode: str,
        confirmed: bool = False,
    ) -> PolicyDecision:
        governance = definition.governance
        return self._policy_engine.evaluate(PolicyInput(
            action="agent_call",
            principal=principal,
            source_platform=source_platform,
            execution_mode=execution_mode,
            tool_name=definition.agent_id,
            risk_level=governance.risk_level,  # type: ignore[arg-type]
            requires_confirmation=False,
            side_effects=governance.side_effects,  # type: ignore[arg-type]
            permission_scope=governance.permission_scope,
            confirmed=confirmed,
        ))

    @staticmethod
    def _authorize_grant(
        profile: SubagentProfile,
        context: AgentGatewayContext,
        grant: DelegationGrant,
    ) -> None:
        if grant.agent_binding_ref != profile.binding_ref:
            raise PermissionError("delegation grant is bound to a different agent")
        action_id = context.execution_scope.task_id
        if action_id and grant.action_ref != action_id:
            raise PermissionError("delegation grant is bound to a different child start")
        if grant.time_budget_seconds > profile.max_runtime_seconds:
            raise PermissionError(
                "delegation time budget exceeds agent runtime limit"
            )

    @staticmethod
    def _append_event(run: ChildAgentRunRecord, event_type, payload: dict[str, object]) -> ChildAgentRunRecord:
        return replace(run, events=(*run.events, ChildAgentRunEvent(
            event_id=new_agent_event_id(),
            agent_run_id=run.definition.agent_run_id,
            type=event_type,
            payload=payload,
        )))


def _merge_events(stored: ChildAgentRunRecord, fresh: ChildAgentRunRecord) -> ChildAgentRunRecord:
    known = {event.event_id for event in stored.events}
    new_events = tuple(event for event in fresh.events if event.event_id not in known)
    return replace(
        fresh,
        definition=stored.definition,
        events=(*stored.events, *new_events),
    )


def _canonicalize_run(
    reserved: ChildAgentRunRecord,
    returned: ChildAgentRunRecord,
) -> ChildAgentRunRecord:
    agent_run_id = reserved.definition.agent_run_id
    return replace(
        returned,
        definition=reserved.definition,
        projection=replace(
            returned.projection,
            agent_run_id=agent_run_id,
        ),
        artifact_index=replace(
            returned.artifact_index,
            agent_run_id=agent_run_id,
            artifacts=tuple(
                replace(artifact, agent_run_id=agent_run_id)
                for artifact in returned.artifact_index.artifacts
            ),
        ),
        events=tuple(
            replace(event, agent_run_id=agent_run_id)
            for event in returned.events
        ),
    )


def _unverified(artifact: AgentArtifact) -> AgentArtifact:
    return replace(artifact, producer_verification_status="unverified")


def _unverified_artifacts(run: ChildAgentRunRecord) -> ChildAgentRunRecord:
    return replace(run, artifact_index=ChildAgentArtifactIndex(
        agent_run_id=run.definition.agent_run_id,
        artifacts=tuple(_unverified(item) for item in run.artifact_index.artifacts),
    ))


def _definition_digest(definition: ChildAgentRunDefinition) -> str:
    return canonical_digest(_DEFINITION.dump_python(
        definition, mode="json", exclude={"agent_run_id": True, "context": {"confirmed"}},
    ))


__all__ = [
    "AgentCapacityUnavailable",
    "AgentGateway",
    "ExternalAgent",
    "AgentRunStorePort",
    "AgentSubmissionOutcomeUnknown",
    "InMemoryAgentRunStore",
    "ReservedAgentSubmission",
]
