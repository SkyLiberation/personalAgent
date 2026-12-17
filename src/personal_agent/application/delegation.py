"""Direct child sessions, deferred execution, and result delivery."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import logging
from threading import Lock
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from personal_agent.capabilities.contracts.grants import DelegationGrant, GrantDependencySet
from personal_agent.kernel.contracts.agent import (
    AgentBindingRef,
    AgentCapacityUnavailable,
    AgentGatewayContext,
    AgentProtocol,
    AgentSubmissionOutcomeUnknown,
    AgentTask,
    ChildAgentRunRecord,
    SubagentProfile,
)
from personal_agent.kernel.contracts.background import CompletionNotice, DeferredOutput, DeferredWorkRef, ParentTaskBinding
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.resource import OperationScope, ResourceRef, ResourceSelector
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool import AgentPreset


_LOGGER = logging.getLogger(__name__)
_PROVIDER_TERMINAL = {
    "completed": "succeeded",
    "completed_degraded": "succeeded",
    "failed": "failed",
    "cancelled": "cancelled",
    "timed_out": "timed_out",
    "blocked_approval": "blocked",
}


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ChildRole(_Record):
    """The parent's proposed specialization, immutable for this local child."""

    persona: str = Field(pattern=r"\S", max_length=2000)
    tools: tuple[str, ...]

    @field_validator("tools")
    @classmethod
    def validate_tools(cls, names: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(names)) != len(names) or any(not name or name.strip() != name for name in names):
            raise ValueError("角色工具必须使用不重复的非空注册名")
        return names


class ChildSession(_Record):
    child_ref: str
    parent: ParentTaskBinding
    profile: str
    protocol: AgentProtocol
    agent_preset: AgentPreset | None
    agent_binding_ref: AgentBindingRef | None
    role: ChildRole | None = None
    output_paths: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_binding(self) -> "ChildSession":
        if self.protocol == "local":
            if self.agent_preset is None or self.agent_binding_ref is not None:
                raise ValueError("本地子会话须绑定预设")
            if self.role and any(not self.agent_preset.tools.allows_name(name) for name in self.role.tools):
                raise ValueError("角色工具超出基础预设范围")
        elif self.role is not None or self.agent_binding_ref is None or self.agent_preset is not None:
            raise ValueError("外部子会话须绑定提供方")
        return self

    def require_current(self, profile: SubagentProfile, preset: AgentPreset | None) -> None:
        if self.profile != profile.agent_id or self.protocol != profile.protocol or self.agent_preset != preset:
            raise PermissionError("子会话的预设或协议已改变，请重新派工。")
        if self.protocol != "local" and self.agent_binding_ref != profile.binding_ref:
            raise PermissionError("外部成员的提供方绑定已变化。")


class ChildActivation(_Record):
    id: str
    action_id: str
    session: ChildSession
    message: str
    input_refs: tuple[ResourceRef, ...]
    source_platform: str
    deadline: datetime
    time_budget_seconds: int

    @property
    def activation_ref(self) -> DeferredWorkRef:
        return DeferredWorkRef(kind="activation", id=self.id)

    @property
    def child_ref(self) -> str:
        return self.session.child_ref

    @property
    def parent(self) -> ParentTaskBinding:
        return self.session.parent

    @property
    def profile(self) -> str:
        return self.session.profile

    @property
    def output_paths(self) -> tuple[str, ...]:
        return self.session.output_paths


@dataclass(frozen=True, slots=True)
class AcceptedActivation:
    child_ref: str
    activation_ref: DeferredWorkRef


class ChildAdmissionUnknown(RuntimeError):
    """The original intent may have committed before its acknowledgement failed."""


class LocalAgentResult(_Record):
    status: Literal["succeeded", "failed", "timed_out", "cancelled", "unknown", "blocked"]
    summary: str = Field(default="", max_length=24_000)
    resource_refs: tuple[ResourceRef, ...] = ()
    outputs: tuple[DeferredOutput, ...] = ()
    tokens: int = Field(default=0, ge=0)
    steps: int = Field(default=0, ge=0)


@dataclass(frozen=True, slots=True)
class ActivationLease:
    activation: ChildActivation
    version: int


@dataclass(frozen=True, slots=True)
class PendingChildDelivery:
    activation: ChildActivation
    result: LocalAgentResult
    sequence: int

    @property
    def notice(self) -> CompletionNotice:
        return CompletionNotice(
            work=self.activation.activation_ref,
            parent=self.activation.parent,
            status=self.result.status,
            summary=self.result.summary,
            resource_refs=self.result.resource_refs,
            outputs=self.result.outputs,
            source_order=self.sequence,
        )


class ContinuableAgentStore(Protocol):
    def admit(
        self, activation: ChildActivation, *, start: bool, intent_digest: str,
        reserve: Callable[[ChildActivation], None] | None,
    ) -> AcceptedActivation: ...

    def recover_admissions(self, reserve: Callable[[ChildActivation], None] | None) -> None: ...

    def require_child(self, parent: ParentTaskBinding, child_ref: str) -> ChildSession: ...

    def close(self, parent: ParentTaskBinding, child_ref: str) -> None: ...

    def is_closed(self, child_ref: str) -> bool: ...

    def claim(self, *, lease_seconds: float) -> ActivationLease | None: ...

    def renew(self, lease: ActivationLease, *, lease_seconds: float) -> bool: ...

    def postpone(self, lease: ActivationLease, *, delay_seconds: float) -> None: ...

    def finish(self, lease: ActivationLease, result: LocalAgentResult) -> None: ...

    def pending_deliveries(self, *, limit: int) -> tuple[PendingChildDelivery, ...]: ...

    def acknowledge_delivery(self, activation_id: str) -> None: ...


class DeferredAgentGateway(Protocol):
    def authorize_profile(self, profile: SubagentProfile, context: AgentGatewayContext) -> None: ...

    def find_submission(self, submission_key: str) -> ChildAgentRunRecord | None: ...

    def submit(
        self, agent_id: str, task: AgentTask, context: AgentGatewayContext, grant: DelegationGrant,
        *, submission_key: str, agent_run_id: str | None = None,
    ) -> ChildAgentRunRecord: ...

    def poll(self, agent_run_id: str, context: AgentGatewayContext) -> ChildAgentRunRecord: ...

    def cancel(self, agent_run_id: str, context: AgentGatewayContext) -> ChildAgentRunRecord: ...

    def timeout(self, agent_run_id: str, context: AgentGatewayContext) -> ChildAgentRunRecord: ...


class ContinuableAgents:
    def __init__(
        self,
        *,
        gateway: DeferredAgentGateway,
        store: ContinuableAgentStore,
        resolve_member: Callable[[ParentTaskBinding, str], tuple[SubagentProfile, AgentPreset | None]],
        run_local: Callable[[ChildActivation, Callable[[], bool]], LocalAgentResult | None],
        enqueue: Callable[[CompletionNotice], object],
        reserve: Callable[[ChildActivation], None] | None = None,
        settle: Callable[[ChildActivation, LocalAgentResult], None] | None = None,
        cancel_local: Callable[[ChildActivation, Literal["cancelled", "timed_out"]], LocalAgentResult | None] | None = None,
        is_parent_closed: Callable[[ParentTaskBinding], bool] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        max_workers: int = 4,
        lease_seconds: float = 10.0,
        poll_seconds: float = 0.5,
    ) -> None:
        if lease_seconds <= 0 or poll_seconds <= 0:
            raise ValueError("child execution lease and poll intervals must be positive")
        self._gateway = gateway
        self._store = store
        self._resolve_member = resolve_member
        self._run_local = run_local
        self._cancel_local = cancel_local
        self._is_parent_closed = is_parent_closed
        self._enqueue = enqueue
        self._reserve = reserve
        self._settle = settle
        self._clock = clock
        self._max_workers = max_workers
        self._lease_seconds = lease_seconds
        self._poll_seconds = poll_seconds
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="child-agent")
        self._active: dict[Future[None], ActivationLease] = {}
        self._lock = Lock()
        self._stopping = False

    def start(
        self, *, parent: ParentTaskBinding, action_id: str, profile: str, task: str,
        input_refs: tuple[ResourceRef, ...] = (), output_paths: tuple[str, ...] = (),
        source_platform: str = "", time_budget_seconds: int | None = None,
        deadline: datetime | None = None, role: ChildRole | None = None,
    ) -> AcceptedActivation:
        selected, preset = self._resolve_member(parent, profile)
        if selected.protocol != "local" and (input_refs or output_paths):
            raise PermissionError("该外部 Agent 只能接收任务文本。")
        action_key = _action_key(parent, action_id)
        child = ChildSession(
            child_ref=f"child_{action_key[:32]}", parent=parent, profile=profile,
            protocol=selected.protocol, output_paths=output_paths, role=role,
            agent_preset=preset, agent_binding_ref=None if preset is not None else selected.binding_ref,
        )
        return self._admit(
            child, selected, action_id, task, input_refs, source_platform,
            time_budget_seconds, deadline, start=True,
        )

    def send(
        self, *, parent: ParentTaskBinding, action_id: str, child_ref: str, message: str,
        input_refs: tuple[ResourceRef, ...] = (), source_platform: str = "",
        time_budget_seconds: int | None = None, deadline: datetime | None = None, read_only: bool = False,
    ) -> AcceptedActivation:
        child = self._store.require_child(parent, child_ref)
        if child.protocol != "local":
            raise PermissionError("该 Agent 的执行协议只支持单次任务。")
        selected, preset = self._resolve_member(parent, child.profile)
        child.require_current(selected, preset)
        if read_only and child.output_paths:
            raise PermissionError("只读任务不能续发给拥有文件写入授权的子会话。")
        return self._admit(
            child, selected, action_id, message, input_refs, source_platform,
            time_budget_seconds, deadline, start=False,
        )

    def close(self, *, parent: ParentTaskBinding, child_ref: str) -> None:
        self._store.close(parent, child_ref)

    def is_closed(self, child_ref: str) -> bool:
        return self._store.is_closed(child_ref)

    def _admit(
        self, child: ChildSession, selected: SubagentProfile, action_id: str, message: str,
        input_refs: tuple[ResourceRef, ...], source_platform: str, time_budget_seconds: int | None,
        deadline: datetime | None, *, start: bool,
    ) -> AcceptedActivation:
        if not action_id or not message.strip():
            raise ValueError("子 Agent 调用需要动作标识和任务文本。")
        if deadline is not None and deadline.utcoffset() is None:
            raise ValueError("子 Agent 截止时间必须包含时区。")
        runtime_limit = selected.max_runtime_seconds
        limit = runtime_limit if time_budget_seconds is None else time_budget_seconds
        if not 0 < limit <= runtime_limit:
            raise ValueError("子 Agent 运行时限超过已批准范围。")
        time_limit = self._clock() + timedelta(seconds=limit)
        activation = ChildActivation(
            id=activation_id(child.parent, action_id),
            action_id=action_id, session=child, message=message, input_refs=input_refs,
            source_platform=source_platform,
            deadline=min(time_limit, deadline) if deadline is not None else time_limit,
            time_budget_seconds=limit,
        )
        self._gateway.authorize_profile(selected, _gateway_context(activation))
        intent_digest = canonical_digest({
            "start": start, "child": child.model_dump(mode="json"), "message": message,
            "input_refs": [ref.model_dump(mode="json") for ref in input_refs],
            "source_platform": source_platform, "requested_time_budget": time_budget_seconds,
            "requested_deadline": deadline.isoformat() if deadline is not None else None,
        })
        return self._store.admit(activation, start=start, intent_digest=intent_digest, reserve=self._reserve)

    def pump(self) -> int:
        """Renew active leases, dispatch available work, and replay result deliveries."""
        with self._lock:
            if self._stopping:
                return 0
            for future, lease in tuple(self._active.items()):
                if not future.done():
                    self._store.renew(lease, lease_seconds=self._lease_seconds)
                    continue
                del self._active[future]
                if (error := future.exception()) is not None:
                    _LOGGER.error(
                        "Child activation %s could not commit; its lease can be recovered",
                        lease.activation.id, exc_info=error,
                    )
            started = 0
            self._store.recover_admissions(self._reserve)
            for _ in range(self._max_workers - len(self._active)):
                lease = self._store.claim(lease_seconds=self._lease_seconds)
                if lease is None:
                    break
                self._active[self._pool.submit(self._advance, lease)] = lease
                started += 1
            return started + self._deliver()

    def shutdown(self) -> None:
        with self._lock:
            self._stopping = True
        self._pool.shutdown(wait=True)

    def _advance(self, lease: ActivationLease) -> None:
        activation = lease.activation
        closed = self._store.is_closed(activation.child_ref) or (
            self._is_parent_closed is not None and self._is_parent_closed(activation.parent)
        )
        expired = self._clock() >= activation.deadline
        try:
            profile, preset = self._resolve_member(activation.parent, activation.profile)
            activation.session.require_current(profile, preset)
            self._gateway.authorize_profile(profile, _gateway_context(activation))
            result = (
                self._advance_local(lease, closed=closed, expired=expired)
                if profile.protocol == "local"
                else self._advance_provider(activation, closed=closed, expired=expired)
            )
        except PermissionError as exc:
            if activation.session.protocol != "local" and self._gateway.find_submission(activation.id) is not None:
                result = LocalAgentResult(status="unknown", summary=f"{exc} 无法确认原外部任务的最终状态。")
            else:
                result = LocalAgentResult(status="blocked", summary=str(exc))
        except AgentSubmissionOutcomeUnknown:
            result = LocalAgentResult(status="unknown", summary="外部任务提交结果未确认，未取得提供方任务标识。")
        except AgentCapacityUnavailable:
            result = None
        except Exception:
            _LOGGER.exception("Child activation %s failed to advance", activation.id)
            if activation.session.protocol == "local":
                result = LocalAgentResult(status="failed", summary="子 Agent 执行失败。")
            elif expired:
                result = LocalAgentResult(status="unknown", summary="期限届满，未能核实外部任务的最终状态。")
            else:
                result = None
        if result is None:
            self._store.postpone(lease, delay_seconds=self._poll_seconds)
        else:
            self._store.finish(lease, result)

    def _advance_local(
        self, lease: ActivationLease, *, closed: bool, expired: bool,
    ) -> LocalAgentResult | None:
        activation = lease.activation
        if not (closed or expired):
            return self._run_local(activation, lambda: self._store.renew(lease, lease_seconds=self._lease_seconds))
        if lease.version == 1:
            return _unstarted_result(closed=closed)
        if self._cancel_local is not None:
            return self._cancel_local(activation, "cancelled" if closed else "timed_out")
        return LocalAgentResult(
            status="unknown" if closed else "timed_out",
            summary="已请求结束子任务，尚未核实其停止状态。" if closed else "子任务已达到运行期限。",
        )

    def _advance_provider(
        self, activation: ChildActivation, *, closed: bool, expired: bool,
    ) -> LocalAgentResult | None:
        context = _gateway_context(activation)
        run = self._gateway.find_submission(activation.id)
        if run is not None and (terminal := _provider_result(run)) is not None:
            return terminal
        if (closed or expired) and run is None:
            return _unstarted_result(closed=closed)
        if closed or expired:
            if run is None or not run.projection.external_task_id:
                raise AgentSubmissionOutcomeUnknown("provider submission has no confirmed task id")
            if expired:
                run = self._gateway.timeout(activation.id, context)
            else:
                run = self._gateway.cancel(activation.id, context)
        elif run is None or not run.projection.external_task_id:
            run = self._gateway.submit(
                activation.profile, AgentTask(task_text=activation.message), context,
                _delegation_grant(activation), submission_key=activation.id, agent_run_id=activation.id,
            )
        else:
            run = self._gateway.poll(activation.id, context)
        terminal = _provider_result(run)
        if terminal is None and expired:
            return LocalAgentResult(status="unknown", summary="期限届满，未能核实外部任务已停止。")
        return terminal

    def _deliver(self) -> int:
        delivered = 0
        for item in self._store.pending_deliveries(limit=32):
            try:
                if self._settle is not None:
                    self._settle(item.activation, item.result)
                self._enqueue(item.notice)
                self._store.acknowledge_delivery(item.activation.id)
            except Exception:
                _LOGGER.exception("Child activation %s could not deliver its result", item.activation.id)
            else:
                delivered += 1
        return delivered


def activation_id(parent: ParentTaskBinding, action_id: str) -> str:
    return f"arun_{_action_key(parent, action_id)[:32]}"


def _action_key(parent: ParentTaskBinding, action_id: str) -> str:
    return canonical_digest({"parent": parent.model_dump(mode="json"), "action": action_id})


def _gateway_context(activation: ChildActivation) -> AgentGatewayContext:
    parent = activation.parent
    return AgentGatewayContext(
        execution_scope=ExecutionScope(
            principal=parent.principal, session_id=parent.session_id,
            turn_id=parent.turn_id, task_id=activation.action_id,
        ),
        source_platform=activation.source_platform,
    )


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
            operations=frozenset({"delegate"}), side_effect_class="external_network",
        ),
        granted_data_egress="content",
        granted_credential_mode="provider_managed",
        retry_family_id=activation.id,
        dependency_set=GrantDependencySet(
            task_revision=1, goal_definition_fingerprint=digest, action_fingerprint=digest,
            capability_definition_revision=1,
            authority_revision=1, policy_bundle_hash="deferred-agent-v1",
        ),
        expires_at=activation.deadline,
        agent_binding_ref=activation.session.agent_binding_ref,
        bounded_sub_goal=activation.message,
        token_budget=1,
        cost_budget=0,
        time_budget_seconds=activation.time_budget_seconds,
        completion_contract="return deferred result and artifact references to parent",
    )


def _provider_result(run: ChildAgentRunRecord) -> LocalAgentResult | None:
    status = _PROVIDER_TERMINAL.get(run.projection.status)
    if status is None:
        return None
    return LocalAgentResult(
        status=status, summary=(run.projection.error or "")[:24_000],
        resource_refs=tuple(item.artifact_ref for item in run.artifact_index.artifacts),
    )


def _unstarted_result(*, closed: bool) -> LocalAgentResult:
    return LocalAgentResult(
        status="cancelled" if closed else "timed_out",
        summary="子任务在派发前被关闭。" if closed else "子任务在派发前已超过期限。",
    )
