"""Admission and control for a published root. A child outlives a single activation."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from personal_agent.application.conversation.deferred_authorization import (
    DeferredWorkAuthorization,
)
from personal_agent.application.conversation.deferred_runtime import (
    DeferredConversation,
)
from personal_agent.kernel.contracts.agent import SubagentProfile
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.resource import ResourceRef

from .contracts import (
    AcceptedActivation,
    ActivationStore,
    ChildActivation,
    ChildRole,
    ChildSession,
    action_key,
    activation_id,
)
from .projections import MemberHistory, Reserved
from .provider import ProviderRegistry


class SubagentRuntime:
    def __init__(
        self,
        registry: ProviderRegistry,
        store: ActivationStore,
        history: MemberHistory,
        deferred: DeferredConversation,
        authorization: DeferredWorkAuthorization,
        storage_keys: Callable[[tuple[str, ...]], tuple[str, ...]],
    ) -> None:
        self._registry = registry
        self._store = store
        self._history = history
        self._deferred = deferred
        self._authority = authorization
        self._storage_keys = storage_keys
        self.profiles = registry.profiles

    def _require_open(self, parent: ParentTaskBinding) -> None:
        if self._authority.parent_closed(parent):
            raise PermissionError("父任务已结束或入口授权已撤销")

    def local_members(self, parent: ParentTaskBinding, *, lead: bool) -> tuple[ChildSession, ...]:
        self._require_open(parent)
        members = self._store.members(parent)
        trace = self._deferred.parent_trace(parent)
        if trace.source_platform != "web":
            return tuple(child for child in members if child.creator == parent)
        identities, timeline = self._history.read(parent)
        current = {entry.child_ref for entry in timeline.values() if entry.parent_turn == parent.turn_id}
        pending = {entry.child_ref for entry in timeline.values() if entry.report is None}
        configured = {profile.agent_id for profile in self.profiles.get(trace.agent_binding.id, ())}
        visible = []
        for child in members:
            identity = identities.get(child.child_ref)
            if identity is None or (identity.creator_turn, identity.provider, identity.profile) != (
                child.creator.turn_id,
                child.provider,
                child.profile,
            ):
                continue
            if child.child_ref not in current:
                if not lead or child.output_paths or child.child_ref in pending:
                    continue
                creator = self._deferred.parent_trace(child.creator)
                if (
                    creator.source_platform != trace.source_platform
                    or creator.agent_binding != trace.agent_binding
                    or creator.final_message is None
                ):
                    continue
            if child.profile not in configured:
                continue
            member = self._registry.resolve(parent, child.profile)
            if child.provider == member.provider.name and child.agent_preset == member.preset:
                visible.append(child)
        return tuple(visible)

    def reserve(self, activation: ChildActivation) -> None:
        # Replaying a registered intent must not allocate a second slot or append another identity.
        if not self._deferred.reserve(
            activation.parent,
            activation.activation_ref,
            child_ref=activation.child_ref,
            output_paths=self._storage_keys(activation.output_paths),
            record=Reserved.of(activation),
        ):
            raise PermissionError("任务的共享额度或写入授权不足。")

    def start(
        self,
        *,
        parent: ParentTaskBinding,
        action_id: str,
        profile: str,
        task: str,
        input_refs: tuple[ResourceRef, ...] = (),
        output_paths: tuple[str, ...] = (),
        source_platform: str = "",
        time_budget_seconds: int | None = None,
        deadline: datetime | None = None,
        role: ChildRole | None = None,
    ) -> AcceptedActivation:
        self._require_open(parent)
        member = self._registry.resolve(parent, profile)
        selected, preset = member.profile, member.preset
        key = action_key(parent, action_id)
        child = ChildSession(
            child_ref=f"child_{key[:32]}",
            creator=parent,
            provider=member.provider.name,
            profile=profile,
            protocol=selected.protocol,
            output_paths=output_paths,
            role=role,
            agent_preset=preset,
            agent_binding_ref=None if preset is not None else selected.binding_ref,
        )
        return self._admit(
            parent,
            child,
            selected,
            action_id,
            task,
            input_refs,
            source_platform,
            time_budget_seconds,
            deadline,
            start=True,
        )

    def send(
        self,
        *,
        parent: ParentTaskBinding,
        action_id: str,
        child_ref: str,
        message: str,
        input_refs: tuple[ResourceRef, ...] = (),
        source_platform: str = "",
        time_budget_seconds: int | None = None,
        deadline: datetime | None = None,
        peer: bool = False,
    ) -> AcceptedActivation:
        self._require_open(parent)
        child = self._store.require_child(parent, child_ref)
        member = self._registry.resolve(parent, child.profile)
        if not member.provider.capabilities.continuable:
            raise PermissionError("该 Agent 的执行协议只支持单次任务。")
        if child.creator != parent:
            if child.output_paths or child not in self.local_members(parent, lead=not peer):
                raise PermissionError("当前任务无法继续该子会话")
        selected = member.profile
        if peer and child.output_paths:
            raise PermissionError("只读任务不能续发给拥有文件写入授权的子会话。")
        return self._admit(
            parent,
            child,
            selected,
            action_id,
            message,
            input_refs,
            source_platform,
            time_budget_seconds,
            deadline,
            start=False,
        )

    def interrupt(self, *, parent: ParentTaskBinding, child_ref: str) -> bool:
        self._require_open(parent)
        return self._store.interrupt(parent, child_ref)

    def close(self, *, parent: ParentTaskBinding, child_ref: str) -> None:
        self._require_open(parent)
        child = self._store.require_child(parent, child_ref)
        if child.creator != parent and child not in self.local_members(parent, lead=True):
            raise PermissionError("不能从新任务关闭此成员")
        self._store.close(parent, child_ref)

    def _admit(
        self,
        parent: ParentTaskBinding,
        child: ChildSession,
        selected: SubagentProfile,
        action_id: str,
        message: str,
        input_refs: tuple[ResourceRef, ...],
        source_platform: str,
        time_budget_seconds: int | None,
        deadline: datetime | None,
        *,
        start: bool,
    ) -> AcceptedActivation:
        if not action_id or not message.strip():
            raise ValueError("子 Agent 调用需要动作标识和任务文本。")
        if deadline is not None and deadline.utcoffset() is None:
            raise ValueError("子 Agent 截止时间必须包含时区。")
        trace = self._deferred.parent_trace(parent)
        if source_platform and trace.source_platform != source_platform:
            raise PermissionError("子任务来源与父任务不一致")
        source_platform = trace.source_platform
        if trace.execution_restrictions and (child.output_paths or child.protocol != "local"):
            raise PermissionError("只读任务只能使用无文件写入授权的本地子会话。")
        runtime_limit = selected.max_runtime_seconds
        limit = runtime_limit if time_budget_seconds is None else time_budget_seconds
        if not 0 < limit <= runtime_limit:
            raise ValueError("子 Agent 运行时限超过已批准范围。")
        time_limit = min(datetime.now(UTC) + timedelta(seconds=limit), self._deferred.deadline_for(parent))
        activation = ChildActivation(
            id=activation_id(parent, action_id),
            parent=parent,
            action_id=action_id,
            session=child,
            message=message,
            input_refs=input_refs,
            source_platform=source_platform,
            deadline=min(time_limit, deadline) if deadline is not None else time_limit,
            time_budget_seconds=limit,
        )
        self._registry.authorize(activation)
        intent_digest = canonical_digest(
            {
                "start": start,
                "child": child.model_dump(mode="json"),
                "message": message,
                "input_refs": [ref.model_dump(mode="json") for ref in input_refs],
                "source_platform": source_platform,
                "requested_time_budget": time_budget_seconds,
                "requested_deadline": deadline.isoformat() if deadline is not None else None,
            }
        )
        return self._store.admit(activation, start=start, intent_digest=intent_digest, reserve=self.reserve)
