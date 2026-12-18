"""Typed declarations and ordered contributions from trusted preset plugins."""

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from langchain_core.tools import BaseTool
from pydantic import BaseModel

from personal_agent.application.conversation.contributions import ParentServices
from personal_agent.application.conversation.models import (
    ChildToolScope,
    InteractionTrace,
)
from personal_agent.application.conversation.request_hooks import (
    ContextHooksFactory,
    ConversationContextHooks,
)
from personal_agent.governance.tool_registry import ToolDefinitionSource, ToolRegistry
from personal_agent.kernel.contracts.tool import AgentPreset, ToolDefinition
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.plugins.core.agent.events import AgentExtension
from personal_agent.plugins.core.agent_loop.model_calls import ModelCalls
from personal_agent.plugins.core.session_data.records import PluginRecord
from personal_agent.plugins.core.system_prompt.sections import PromptProvider
from personal_agent.plugins.core.tools.control_tools import ControlTool
from personal_agent.plugins.core.tools.durable_tools import DurableToolPolicy
from personal_agent.plugins.core.tools.requests import ActionProjection
from personal_agent.plugins.core.tools.session_tools import BatchGuard
from personal_agent.plugins.core.tools.step import (
    HistoryResourceCheck,
    LocalCapability,
    ToolDirectory,
    ToolStepHandler,
)
from personal_agent.plugins.session.session_projection.state import ProjectionDefinition

ChildGrant = Callable[[ChildToolScope, str, object], bool]
StepFactory = Callable[[HistoryResourceCheck | None], ToolStepHandler]
CanAsk = Callable[[InteractionTrace], bool]
ControlFactory = Callable[[CanAsk], ControlTool]


@dataclass(frozen=True, slots=True)
class ToolGroup:
    definitions: tuple[BaseTool | ToolDefinition, ...]
    step: ToolStepHandler | StepFactory | None = None
    durable: DurableToolPolicy | None = None
    child_grant: ChildGrant | None = None
    result_reader: bool = False
    inherits_read_only: bool = False
    actions: ActionProjection | None = None
    check_batch: BatchGuard | None = None

    @property
    def names(self) -> frozenset[str]:
        return frozenset(tool.name for tool in self.definitions)

    def register(self, registry: ToolRegistry) -> None:
        if self.durable is not None and self.durable.name not in self.names:
            raise ValueError("持久策略缺少对应的工具定义")
        for definition in self.definitions:
            registry.register(definition)
            if self.result_reader:
                registered = registry.get_definition(definition.name)
                if registered is None or registered.governance.business_effect != "read":
                    raise ValueError("结果轮只允许登记只读操作")

    def bind_step(self, validate_history: HistoryResourceCheck | None) -> ToolStepHandler | None:
        handler = self.step(validate_history) if callable(self.step) else self.step
        if handler is not None and not handler.tool_names <= self.names:
            raise ValueError("工具步骤只能处理本次装配的定义")
        return handler


LocalOperations = tuple[ToolStepHandler, tuple[LocalCapability, ...]]


@dataclass(frozen=True, slots=True)
class PluginContribution:
    """One trusted provider's ordered declarations. Nothing is installed during construction."""

    tools: tuple[ToolGroup, ...] = ()
    local: tuple[LocalOperations, ...] = ()
    controls: tuple[ControlTool | ControlFactory, ...] = ()
    hooks: tuple[AgentExtension, ...] = ()
    prompt_providers: tuple[PromptProvider, ...] = ()
    sources: tuple[ToolDefinitionSource, ...] = ()
    directory: ToolDirectory | None = None
    context_hooks_factory: ContextHooksFactory | None = None
    parent: ParentServices = ParentServices()

    def __post_init__(self) -> None:
        if not isinstance(self.prompt_providers, tuple) or not all(
            isinstance(provider, PromptProvider) for provider in self.prompt_providers
        ):
            raise TypeError("提示贡献必须是 PromptProvider 元组")


@dataclass(frozen=True, slots=True)
class InstalledContribution:
    name: str
    value: PluginContribution


@dataclass(frozen=True, slots=True)
class Plugin:
    """Trusted entry point. Dishka resolves typed service and contribution factories."""

    contribute: Callable[..., PluginContribution | Iterator[PluginContribution]] | None = None
    services: tuple[Callable[..., object], ...] = ()
    host_services: tuple[Callable[..., object], ...] = ()
    config: type[BaseModel] | None = None
    collects: tuple[type, ...] = ()
    requires: tuple[str, ...] = ()
    session_records: tuple[type[PluginRecord], ...] = ()
    session_projections: tuple[ProjectionDefinition, ...] = ()

    def __post_init__(self) -> None:
        if self.config is not None and not (isinstance(self.config, type) and issubclass(self.config, BaseModel)):
            raise TypeError("插件配置必须声明 Pydantic 模型类型")
        if not isinstance(self.requires, tuple) or any(not isinstance(name, str) or not name for name in self.requires):
            raise TypeError("预设依赖须声明为插件名元组")
        AgentPreset.unique_plugins(self.requires)
        if any(not isinstance(service, type) for service in self.collects):
            raise TypeError("插件收集项必须是服务类型")
        if not isinstance(self.session_records, tuple):
            raise TypeError("会话记录声明必须是类型元组")
        if not isinstance(self.session_projections, tuple) or any(
            not isinstance(definition, ProjectionDefinition) for definition in self.session_projections
        ):
            raise TypeError("会话投影声明必须是投影定义元组")
        if self.contribute is None and not self.services and not self.host_services and not self.session_projections:
            raise ValueError("插件至少需要声明服务或会话贡献")
        if (self.contribute is not None and not callable(self.contribute)) or not all(
            map(callable, (*self.services, *self.host_services))
        ):
            raise TypeError("插件必须提供可调用的工厂")


@dataclass(frozen=True, slots=True)
class SessionContributions:
    """Contributions shared by the loop, tool service and inventory for one preset."""

    binding: AgentPreset
    installed: Mapping[str, PluginContribution]
    prompts: PromptCatalog
    directory: ToolDirectory | None
    hooks: tuple[AgentExtension, ...]
    prompt_providers: tuple[PromptProvider, ...]
    context_hooks_factory: ContextHooksFactory | None
    parent: ParentServices

    @classmethod
    def combine(cls, binding: AgentPreset, contributions: list[InstalledContribution],
                prompts: PromptCatalog) -> "SessionContributions":
        installed = {item.name: item.value for item in contributions}
        plugins = installed.values()
        if not all(isinstance(plugin, PluginContribution) for plugin in plugins):
            raise TypeError("插件工厂必须返回 PluginContribution")
        directories = [item.directory for item in plugins if item.directory is not None]
        if len(directories) > 1:
            raise ValueError("同一预设只能安装一个工具目录投影")
        factories = [item.context_hooks_factory for item in plugins if item.context_hooks_factory is not None]
        if len(factories) > 1:
            raise ValueError("同一预设只能安装一个上下文工厂")
        return cls(
            binding, MappingProxyType(installed), prompts, directories[0] if directories else None,
            hooks=tuple(hook for plugin in plugins for hook in plugin.hooks),
            prompt_providers=tuple(provider for plugin in plugins for provider in plugin.prompt_providers),
            context_hooks_factory=factories[0] if factories else None,
            parent=ParentServices.combine(tuple(plugin.parent for plugin in plugins)),
        )

    def bind_context(self, calls: ModelCalls) -> ConversationContextHooks:
        """Bind a new context to this driver's route, usage and activation checks."""
        if self.context_hooks_factory is None:
            return ConversationContextHooks()
        return self.context_hooks_factory(
            generate=lambda request, run_ref, history: calls.generate_model(
                request, run_ref=run_ref, history=history,
            ),
            record_usage=calls.record_model_usage,
        )
