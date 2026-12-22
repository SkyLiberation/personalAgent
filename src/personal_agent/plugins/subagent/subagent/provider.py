"""Freeze named execution providers and their per-root offers for one deployment."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from personal_agent.application.conversation.deferred_runtime import (
    DeferredConversation,
)
from personal_agent.kernel.contracts.agent import AgentGatewayContext, SubagentProfile
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.tool import AgentPreset

from .contracts import (
    ActivationLease,
    ActivationResult,
    ChildActivation,
    gateway_context,
)


@dataclass(frozen=True, slots=True)
class Capabilities:
    continuable: bool = False
    resources: bool = False
    roles: bool = False


@dataclass(frozen=True, slots=True)
class Attempt:
    lease: ActivationLease
    closed: bool
    expired: bool
    renew: Callable[[], bool]


@dataclass(frozen=True, slots=True)
class SubagentProvider:
    name: str
    capabilities: Capabilities
    offers: Mapping[str, tuple[SubagentProfile, ...]]
    advance: Callable[[Attempt], ActivationResult | None]


@dataclass(frozen=True, slots=True)
class Member:
    provider: SubagentProvider
    profile: SubagentProfile
    preset: AgentPreset | None


class ProviderRegistry:
    def __init__(
        self,
        providers: list[SubagentProvider],
        roots: Mapping[str, AgentPreset],
        child: Callable[[AgentPreset, str], AgentPreset],
        deferred: DeferredConversation,
        authorize: Callable[[SubagentProfile, AgentGatewayContext], None],
        *,
        local_enabled: bool,
    ) -> None:
        self._parent = deferred.parent_trace
        self._roots = roots
        self._authorize = authorize
        self._members: dict[tuple[str, str], Member] = {}
        names = set()
        profiles: dict[str, list[SubagentProfile]] = {
            key: [] for key, root in roots.items() if "delegation" in root.plugins
        }
        for provider in providers:
            if not provider.name.strip() or provider.name in names:
                raise ValueError(f"子 Agent Provider 名称为空或重复 {provider.name}")
            names.add(provider.name)
            for root, offers in provider.offers.items():
                if root not in profiles:
                    raise ValueError(f"预设 {root} 没有委派授权")
                parent = roots[root]
                for profile in offers:
                    key = root, profile.agent_id
                    if key in self._members:
                        raise ValueError(f"成员绑定重复 {key}")
                    if profile.protocol == "local":
                        if not local_enabled:
                            raise ValueError("部署未允许本地子会话")
                        preset = child(parent, profile.agent_id)
                    else:
                        if parent.external_agents is not None and profile.agent_id not in parent.external_agents:
                            raise ValueError(f"预设 {root} 未授权外部成员 {profile.agent_id}")
                        preset = None
                    self._members[key] = Member(provider, profile, preset)
                    profiles[root].append(profile)
        for root, selected in profiles.items():
            parent = roots[root]
            if local_enabled:
                expected = ("local",) if parent.children is None else parent.children
                if missing := set(expected) - {p.agent_id for p in selected if p.protocol == "local"}:
                    raise ValueError(f"预设 {root} 缺少本地成员 {sorted(missing)}")
            required = parent.external_agents or ()
            if missing := set(required) - {p.agent_id for p in selected if p.protocol != "local"}:
                raise ValueError(f"预设 {root} 指定了未启用的外部成员 {sorted(missing)}")
        self.profiles = MappingProxyType({root: tuple(items) for root, items in profiles.items()})

    def resolve(self, parent: ParentTaskBinding, name: str) -> Member:
        binding = self._parent(parent).agent_binding
        if self._roots.get(binding.id) != binding:
            raise PermissionError("父会话的委派配置已变化")
        member = self._members.get((binding.id, name))
        if member is None:
            raise PermissionError("成员预设不可用")
        return member

    def authorize(self, activation: ChildActivation) -> SubagentProvider:
        member = self.resolve(activation.parent, activation.profile)
        child = activation.session
        if child.provider != member.provider.name:
            raise PermissionError("成员的执行 Provider 已变化")
        child.require_current(member.profile, member.preset)
        capabilities = member.provider.capabilities
        if (activation.input_refs or child.output_paths) and not capabilities.resources:
            raise PermissionError("该 Agent 只能接收任务文本。")
        if child.role is not None and not capabilities.roles:
            raise PermissionError("该 Agent 不支持动态角色")
        self._authorize(member.profile, gateway_context(activation))
        return member.provider
