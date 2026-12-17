"""Resolve only the deployment's published roles, never package names from a request."""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from personal_agent.application.conversation.errors import ConversationInputError, ConversationOperationConflict
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.tool import AgentPreset


@dataclass(frozen=True, slots=True)
class AgentRoles:
    roots: Mapping[str, AgentPreset]
    children: Mapping[str, AgentPreset]

    @classmethod
    def compile(cls, settings: Settings) -> "AgentRoles":
        presets = {preset.id: preset for preset in settings.profile.compositions}
        return cls(
            MappingProxyType({name: presets[name].binding(settings.conversation_tools)
                              for name in settings.profile.root_ids}),
            MappingProxyType({name: preset.binding() for name, preset in presets.items()
                              if name not in settings.profile.root_ids}),
        )

    @property
    def default(self) -> AgentPreset:
        return next(iter(self.roots.values()))

    def root(self, name: str | None = None, *, recorded: AgentPreset | None = None) -> AgentPreset:
        if recorded is not None:
            if self.roots.get(recorded.id) != recorded or name not in (None, recorded.id):
                raise ConversationOperationConflict("会话预设或配置已变化，请恢复原配置或新建会话")
            return recorded
        if name is None:
            return self.default
        if name not in self.roots:
            raise ConversationInputError("主会话预设不可用")
        return self.roots[name]

    @property
    def local_profiles(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(
            name for parent in self.roots.values() if "delegation" in parent.plugins
            for name in self.members(parent)
        ))

    def members(self, parent: AgentPreset) -> tuple[str, ...]:
        if self.roots.get(parent.id) != parent or "delegation" not in parent.plugins:
            raise PermissionError("父会话的委派配置已变化")
        return ("local",) if parent.children is None else parent.children

    def child(self, parent: AgentPreset, profile: str) -> AgentPreset:
        if profile not in self.members(parent):
            raise PermissionError("成员预设不可用")
        return parent if profile == "local" else self.children[profile]
