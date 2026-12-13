"""Build one deployment's definitions and bind scoped behavior per conversation."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

from langchain_core.tools import BaseTool

from personal_agent.application.conversation.agent_events import AgentExtension
from personal_agent.application.conversation.control_tools import ControlTool
from personal_agent.application.conversation.durable_tools import DurableToolPolicy, DurableTools
from personal_agent.application.conversation.models import DelegatedTurnSource, InteractionTrace
from personal_agent.application.conversation.ports import ConversationRevisionStore, InteractionToolPort
from personal_agent.application.conversation.session_tools import SessionTools, SessionToolsFactory, ToolAccess
from personal_agent.application.conversation.tool_step import (
    ActionGuide,
    CurrentToolCapabilities,
    HistoryResourceCheck,
    LocalCapability,
    ToolGuidance,
    ToolLoader,
    ToolStepHandler,
    ToolStepHandlers,
)
from personal_agent.governance import ToolExecutor
from personal_agent.governance.registry import ToolDefinitionSource
from personal_agent.kernel.contracts.tool import ConversationToolProfile, ToolDefinition
from personal_agent.kernel.prompt_registry import PromptCatalog

ChildGrant = Callable[[DelegatedTurnSource, str, object], bool]
StepFactory = Callable[[HistoryResourceCheck | None], ToolStepHandler]
CanAsk = Callable[[InteractionTrace], bool]
ControlFactory = Callable[[CanAsk], ControlTool]


@dataclass(frozen=True, slots=True)
class ToolGroup:
    definitions: tuple[BaseTool | ToolDefinition, ...]
    step: ToolStepHandler | StepFactory | None = None
    durable: DurableToolPolicy | None = None
    guidance: ToolGuidance | None = None
    child_grant: ChildGrant | None = None
    result_reader: bool = False
    inherits_read_only: bool = False

    @property
    def names(self) -> frozenset[str]:
        return frozenset(tool.name for tool in self.definitions)

    def register(self, executor: ToolExecutor) -> None:
        if self.durable is not None and self.durable.name not in self.names:
            raise ValueError("持久策略缺少对应的工具定义")
        for definition in self.definitions:
            executor.register(definition)
            if self.result_reader:
                registered = executor.get_definition(definition.name)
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
    action_guides: tuple[ActionGuide, ...] = ()
    extensions: tuple[AgentExtension, ...] = ()
    sources: tuple[ToolDefinitionSource, ...] = ()


@dataclass(frozen=True, slots=True)
class SessionContributions:
    """Immutable bindings. Dynamic catalogs and caller grants are read again on each step."""

    tools: InteractionToolPort
    journal: ConversationRevisionStore
    prompts: PromptCatalog
    behaviors: tuple[ToolGroup, ...]
    local: tuple[LocalOperations, ...]
    controls: tuple[ControlTool | ControlFactory, ...]
    loader: ToolLoader
    action_guides: tuple[ActionGuide, ...]

    @classmethod
    def assemble(cls, plugins: list[PluginContribution], executor: ToolExecutor,
                 journal: ConversationRevisionStore, prompts: PromptCatalog, loader: ToolLoader) -> "SessionContributions":
        if any(not isinstance(plugin, PluginContribution) for plugin in plugins):
            raise TypeError("插件工厂必须返回 PluginContribution")
        groups = tuple(group for plugin in plugins for group in plugin.tools)
        local = tuple(item for plugin in plugins for item in plugin.local)
        if any(not handler.local or not capabilities for handler, capabilities in local):
            raise ValueError("会话本地操作需要本地处理器和能力声明")
        for group in groups:
            group.register(executor)
        for plugin in plugins:
            for source in plugin.sources:
                executor.register_source(source)
        executor.seal(frozenset(name for handler, _ in local for name in handler.tool_names))
        return cls(executor, journal, prompts, groups, local,
                   tuple(control for plugin in plugins for control in plugin.controls), loader,
                   tuple(guide for plugin in plugins for guide in plugin.action_guides))

    def allows_child(self, source: DelegatedTurnSource, name: str, args: object) -> bool:
        return any(item.child_grant is not None and name in item.names and item.child_grant(source, name, args)
                   for item in self.behaviors)

    def for_session(
        self, profile: ConversationToolProfile, access: ToolAccess | None, *, child: bool
    ) -> SessionToolsFactory:
        behaviors = tuple(item for item in self.behaviors if not child or item.child_grant is not None)
        return partial(
            self._bind, profile=profile, access=access, behaviors=behaviors, local=() if child else self.local
        )

    def _bind(
        self,
        current: CurrentToolCapabilities,
        validate_history: HistoryResourceCheck | None,
        can_ask: CanAsk,
        *,
        profile: ConversationToolProfile,
        access: ToolAccess | None,
        behaviors: tuple[ToolGroup, ...],
        local: tuple[LocalOperations, ...],
    ) -> SessionTools:
        handlers: list[ToolStepHandler] = []
        for item in behaviors:
            if (handler := item.bind_step(validate_history)) is not None:
                handlers.append(handler)
        handlers.extend(handler for handler, _ in local)
        for factory in self.controls:
            control = factory(can_ask) if callable(factory) else factory
            handlers.append(ToolStepHandler(control.key, control=control))
        guides = tuple(item.guidance for item in behaviors if item.guidance is not None)
        registry = ToolStepHandlers(
            tuple(handlers),
            guides=guides,
            action_guides=self.action_guides,
            loader=self.loader,
            current=current,
            local_capabilities=tuple(capability for _, group in local for capability in group),
        )
        durable = DurableTools(
            tuple(item.durable for item in behaviors if item.durable is not None), self.journal, self.prompts
        )
        inherited = frozenset(name for item in behaviors if item.inherits_read_only for name in item.names)
        return SessionTools(
            binding=profile,
            handlers=registry,
            port=self.tools,
            durable=durable,
            prompts=self.prompts,
            access=access,
            inherits_read_only=inherited,
            result_readers=frozenset(name for item in behaviors if item.result_reader for name in item.names),
        )
