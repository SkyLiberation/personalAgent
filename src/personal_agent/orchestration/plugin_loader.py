"""Load trusted packages and connect each preset to its Dishka component."""

from collections.abc import Callable, Mapping
from importlib.metadata import entry_points
from typing import NewType

from dishka import Container, Provider
from pydantic import BaseModel, ValidationError

from personal_agent.agents import ExternalAgent
from personal_agent.application.conversation.resource_policy import ResourcePolicy
from personal_agent.capabilities.contracts.model_failure import RequestErrorHandler
from personal_agent.application.conversation.tool_results import SpillPolicy
from personal_agent.governance.tool_registry import ToolRegistry
from personal_agent.governance.tool_policies import ToolPolicy
from personal_agent.capabilities.tool_hooks import ToolHooks
from personal_agent.infra.model_providers import ModelAdapter
from personal_agent.kernel.config import Settings
from personal_agent.kernel.config_models import CORE_PLUGINS, PluginSpec, Preset
from personal_agent.kernel.contracts.tool import AgentPreset

from .conversation_tools import InstalledContribution, Plugin, PluginContribution
from .plugins import BUILTINS, execution_resources


def _install_contribution(provider: Provider, name: str, factory: Callable) -> None:
    # Keep the original factory (including its generator lifetime) under a private Dishka key.
    key = NewType(name, PluginContribution)
    _register(provider, factory, provides=key)

    def installed(value: key) -> InstalledContribution:
        return InstalledContribution(name, value)

    provider.provide(installed)


def _register(provider: Provider, factory: Callable, *, provides: NewType | None = None) -> None:
    """Only the composition root can connect Dishka components or resolve them dynamically."""
    start = len(provider.factories)
    provider.provide(factory, provides=provides)
    for declaration in provider.factories[start:]:
        if provider.component and declaration.provides.type_hint in (ModelAdapter, RequestErrorHandler):
            raise ValueError("模型适配器与恢复处理器只能由部署提供")
        if provider.component and declaration.provides.type_hint is ToolPolicy:
            raise ValueError("网关策略只能由部署提供")
        if provider.component and declaration.provides.type_hint is ExternalAgent:
            raise ValueError("外部 Agent 只能由部署提供")
        if declaration.provides.type_hint in (PluginContribution, InstalledContribution):
            raise ValueError("会话贡献须通过 Plugin.contribute 提供")
        if not provider.component and declaration.provides.type_hint in (ToolHooks, ResourcePolicy):
            raise ValueError("工具和资源策略只能由预设提供")
        keys = (declaration.provides, *declaration.dependencies, *declaration.kw_dependencies.values())
        if any(key.component is not None or key.type_hint is Container for key in keys):
            raise ValueError("插件工厂须按类型注入服务，不能指定组件或直接使用容器")


def install_host(provider: Provider, settings: Settings) -> dict[str, Plugin]:
    available = entry_points(group="personal_agent.plugins")
    packages = {}
    for name in settings.profile.installed_plugins:
        matches = available.select(name=name)
        if len(matches) + int(name in BUILTINS) != 1:
            raise ValueError(f"插件 {name} 必须匹配唯一的内置声明或 personal_agent.plugins 入口")
        plugin = BUILTINS[name] if name in BUILTINS else next(iter(matches)).load()
        if not isinstance(plugin, Plugin):
            raise TypeError(f"插件 {name} 必须提供 Plugin 声明")
        model_plugin = name in settings.profile.model_plugins
        if model_plugin and (plugin.services or plugin.config or plugin.collects or plugin.requires or plugin.contribute):
            raise ValueError(f"模型插件 {name} 只能声明部署服务")
        if name in settings.profile.tool_plugins and (plugin.contribute or plugin.config or plugin.requires):
            raise ValueError(f"工具基础插件 {name} 不能授予业务能力")
        start = len(provider.factories)
        for factory in plugin.host_services:
            _register(provider, factory)
        contributes_model = any(
            item.provides.type_hint in (ModelAdapter, RequestErrorHandler) for item in provider.factories[start:]
        )
        if contributes_model != model_plugin:
            raise ValueError(f"模型适配器与请求恢复插件须通过 model_plugins 装配，检查 {name}")
        if name not in settings.profile.tool_plugins and any(
            item.provides.type_hint is ToolPolicy for item in provider.factories[start:]
        ):
            raise ValueError("网关策略须通过 tool_plugins 装配")
        packages[name] = plugin
    return packages


def _constant(value: BaseModel):
    return lambda: value


def install_preset(provider: Provider, preset: Preset, binding: AgentPreset, packages: Mapping[str, Plugin],
                   tool_plugins: tuple[str, ...]) -> None:
    provider.provide(_constant(binding), provides=AgentPreset)
    # Infrastructure services live in the preset scope without changing its grants.
    required = (PluginSpec(name=name) for name in (*CORE_PLUGINS, *tool_plugins) if name not in binding.plugins)
    for spec in (*required, *preset.plugins):
        plugin = packages[spec.name]
        if missing := set(plugin.requires).difference(binding.plugins):
            raise ValueError(f"预设 {preset.id} 的插件 {spec.name} 缺少依赖 {sorted(missing)}")
        if plugin.config is not None:
            try:
                config = plugin.config.model_validate(spec.config, extra="forbid")
            except ValidationError as error:
                fields = [item["loc"] for item in error.errors(include_input=False)]
                raise ValueError(f"预设 {preset.id} 的插件 {spec.name} 配置无效 {fields}") from None
            provider.provide(_constant(config), provides=plugin.config)
        elif spec.config:
            raise ValueError(f"插件 {spec.name} 不接受配置")
        for service in plugin.collects:
            provider.collect(service)
        start = len(provider.factories)
        for factory in plugin.services:
            _register(provider, factory)
        if spec.name not in tool_plugins and any(
            item.provides.type_hint in (ToolRegistry, SpillPolicy) for item in provider.factories[start:]
        ):
            raise ValueError("工具根注册表与原文保存策略只能由 tool_plugins 提供")
        if plugin.contribute is not None:
            _install_contribution(provider, spec.name, plugin.contribute)
    if sum(item.provides.type_hint is ToolRegistry for item in provider.factories) != 1:
        raise ValueError(f"预设 {preset.id} 必须有且仅有一个工具根注册表")
    policies = sum(item.provides.type_hint is ResourcePolicy for item in provider.factories)
    if policies > 1:
        raise ValueError(f"预设 {preset.id} 只能提供一个资源策略插件")
    if not policies:
        provider.provide(execution_resources)
