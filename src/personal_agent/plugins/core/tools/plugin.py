"""One preset's tool registry, session bindings and governed batch execution."""

from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack
from dataclasses import dataclass
from functools import partial
from types import MappingProxyType
from typing import Protocol

from dishka import AnyOf

from personal_agent.application.conversation.final_delivery import FinalDelivery
from personal_agent.application.conversation.models import (
    ChildToolScope,
    EffectiveCapabilities,
    InteractionTrace,
)
from personal_agent.application.conversation.ports import InteractionToolPort
from personal_agent.application.conversation.resource_policy import ResourcePolicy
from personal_agent.application.conversation.service import InteractionChannels
from personal_agent.capabilities.events import CapabilityEvents
from personal_agent.capabilities.tool_hooks import ToolHooks, ToolStages
from personal_agent.governance import ToolExecutor, ToolGateway
from personal_agent.governance.policy import PolicyEngine
from personal_agent.governance.tool_policies import ToolLimits
from personal_agent.governance.tool_registry import ToolRegistry
from personal_agent.kernel.contracts.tool import AgentPreset, ToolDefinition
from personal_agent.kernel.contracts.tool_runtime import (
    ToolAuditSink,
    ToolGatewayContext,
)
from personal_agent.kernel.observability import PolicyDecisionRecorder
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.agent_roles import AgentRoles
from personal_agent.orchestration.plugin_api import (
    CanAsk,
    ControlFactory,
    LocalOperations,
    Plugin,
    PluginContribution,
    SessionContributions,
    ToolGroup,
)
from personal_agent.plugins.core.agent_loop.step_settlement import StepSettlement
from personal_agent.plugins.core.agent_loop.turn_policy import TurnPolicy
from personal_agent.plugins.core.session_data.journal import SessionData

from .admission import turn_allows_tool
from .batch import BatchWait, ToolBatch
from .control_tools import ControlTool
from .durable_tools import DurableTools
from .execution import ToolExecution
from .results import SpillPolicy, ToolResults
from .session_tools import (
    CaptureToolAccess,
    ProgramRegistry,
    SessionTools,
)
from .step import (
    HistoryResourceCheck,
    ToolDirectory,
    ToolStepCall,
    ToolStepHandler,
    ToolStepHandlers,
)

DefinitionLookup = Callable[[str], ToolDefinition | None]
BindToolAccess = Callable[[DefinitionLookup], CaptureToolAccess | None]


@dataclass(frozen=True, slots=True)
class BoundTools:
    """Projection and execution for the same driver and preset."""
    session: SessionTools
    batch: ToolBatch


class ToolAuthorization(Protocol):
    def authorize(self, definition: ToolDefinition, args: object, context: ToolGatewayContext, *, preset_id: str) -> bool: ...


def tool_executor(
    binding: AgentPreset, events: CapabilityEvents, prompts: PromptCatalog, audit: ToolAuditSink,
    policy: PolicyEngine, recorder: PolicyDecisionRecorder, access: ToolAuthorization,
    workers: ExitStack, registry: ToolRegistry, stages: ToolStages, limits: ToolLimits, results: ToolResults,
) -> AnyOf[ToolExecutor, InteractionToolPort]:
    # Some contributions require the interaction port before their definitions exist.
    def current(candidate: ToolDefinition) -> bool:
        live = registry.get_definition(candidate.name)
        return live is not None and live.binding == candidate.binding

    gateway = ToolGateway(
        current=current, retain_dispatch=results.retain_dispatch,
        capability_events=events, prompts=prompts, audit_sink=audit, stages=stages, limits=limits,
        policy_engine=policy, policy_decisions=recorder, authorize_dispatch=partial(access.authorize, preset_id=binding.id),
    )
    executor = ToolExecutor(registry, gateway, prompts)
    workers.callback(executor.close)
    return executor


@dataclass(frozen=True, slots=True)
class Tools:
    binding: AgentPreset
    executor: ToolExecutor
    installed: Mapping[str, PluginContribution]
    stages: ToolStages
    results: ToolResults
    behaviors: tuple[ToolGroup, ...]
    local: tuple[LocalOperations, ...]
    controls: tuple[ControlTool | ControlFactory, ...]
    programs: ProgramRegistry | None
    directory: ToolDirectory | None
    journal: SessionData
    prompts: PromptCatalog

    @property
    def registry(self) -> ToolRegistry:
        return self.executor.registry

    def child_candidates(self, parent: InteractionTrace, platform: str) -> Iterator[ToolDefinition]:
        """Recheck the policy snapshot without round-tripping through a model schema."""
        candidates = self.executor.interaction_definitions(principal=parent.principal, source_platform=platform)
        for candidate in candidates:
            current = self.registry.get_definition(candidate.name)
            if current is not None and current.binding == candidate.binding and self.child_eligible(parent, current):
                yield current

    def child_eligible(self, parent: InteractionTrace, definition: ToolDefinition) -> bool:
        governance = definition.governance
        return (self.permits(definition) and not governance.requires_confirmation
                and governance.exposure == "public_agent"
                and turn_allows_tool(parent, definition.name, read_only=governance.business_effect == "read",
                                     planning_safe=governance.planning_safe))

    def permits(self, definition: ToolDefinition) -> bool:
        return self.registry.allows(definition.name) and self.binding.tools.allows(definition.name, definition.group)

    def allows_child(self, scope: ChildToolScope, name: str, args: object) -> bool:
        return any(item.child_grant is not None and name in item.names and item.child_grant(scope, name, args)
                   for item in self.behaviors)

    def bind(
        self, binding: AgentPreset, *, access: BindToolAccess, child: bool, resources: ResourcePolicy,
        reconcile: Callable[[InteractionTrace], InteractionTrace],
        channels: InteractionChannels, validate_history: HistoryResourceCheck | None,
        settlement: StepSettlement, delivery: FinalDelivery,
        rounds: TurnPolicy, deferred: BatchWait | None,
    ) -> BoundTools:
        """Bind one driver. Each projection and dispatch rechecks current permissions."""
        tools = self._session(
            binding, validate_history, channels.can_ask, access(self.registry.get_definition), child=child, rounds=rounds,
        )
        execution = ToolExecution(
            journal=self.journal, settlement=settlement, tools=tools, stages=self.stages, resources=resources, prompts=self.prompts,
            results=self.results, approval_channel_open=channels.approval_channel_open, policy=rounds,
        )
        batch = ToolBatch(
            journal=self.journal.readonly, settlement=settlement, delivery=delivery, execution=execution,
            reconcile=reconcile, resources=resources, prompts=self.prompts, deferred=deferred,
        )
        return BoundTools(tools, batch)

    def _session(
        self, binding: AgentPreset, validate_history: HistoryResourceCheck | None,
        can_ask: CanAsk, capture_access: CaptureToolAccess | None, *, child: bool, rounds: TurnPolicy,
    ) -> SessionTools:
        behaviors = tuple(g for g in self.behaviors if not child or g.child_grant is not None)
        local = () if child else self.local
        handlers: list[ToolStepHandler] = []
        for item in behaviors:
            if (handler := item.bind_step(validate_history)) is not None:
                handlers.append(handler)
        handlers.extend(handler for handler, _ in local)
        for factory in self.controls:
            control = factory(can_ask) if callable(factory) else factory
            handlers.append(ToolStepHandler(control.key, control=control))

        def current(call: ToolStepCall) -> EffectiveCapabilities:
            # Directory handlers re-read the bound session at admission and execution.
            return session.effective_capabilities(run_ref=call.scope.turn_id, source_platform=call.source_platform)

        if (programs := self.programs) is not None:
            handlers.append(ToolStepHandler(
                programs.key, tool_names=frozenset({programs.name}), local=True, repeatable_in_batch=True,
                execute=lambda call: programs.execute(call, session, rounds.dispatch_feedback),
            ))

        registry = ToolStepHandlers(
            tuple(handlers),
            directory=self.directory,
            projections={name: group.actions for group in behaviors if group.actions is not None for name in group.names},
            current=current,
            local_capabilities=tuple(capability for _, group in local for capability in group),
        )
        durable = DurableTools(
            tuple(item.durable for item in behaviors if item.durable is not None), self.journal, self.prompts
        )
        inherited = frozenset(name for item in behaviors if item.inherits_read_only for name in item.names)
        session = SessionTools(
            binding=binding, journal=self.journal.readonly,
            allows=self.registry.allows, programs=self.programs,
            handlers=registry,
            port=self.executor,
            durable=durable,
            prompts=self.prompts,
            capture_access=capture_access,
            inherits_read_only=inherited,
            batch_guards=tuple((item.names, item.check_batch) for item in behaviors if item.check_batch is not None),
            result_readers=frozenset(name for item in behaviors if item.result_reader for name in item.names),
        )
        return session


class ToolHost:
    """Route trusted host operations to the configured roots of one deployment."""

    def __init__(self, presets: list[Tools], roles: AgentRoles) -> None:
        by_id = {preset.binding.id: preset for preset in presets}
        expected = {**roles.roots, **roles.children}
        if len(by_id) != len(presets) or {key: item.binding for key, item in by_id.items()} != expected:
            raise ValueError("每个部署预设必须绑定唯一且匹配的工具服务")
        self.presets = MappingProxyType({key: by_id[key] for key in expected})
        self._default = self.presets[roles.default.id].executor
        self.invoke_direct = self._default.invoke_direct

    def stop_accepting(self) -> None:
        # Close admission on every preset even if one shutdown hook fails.
        with ExitStack() as stops:
            for preset in self.presets.values():
                stops.callback(preset.executor.stop_accepting)

    def registry(self, preset_id: str) -> ToolRegistry:
        return self.presets[preset_id].registry

    def list_tools(self, *, include_internal: bool) -> tuple[ToolDefinition, ...]:
        if include_internal:
            return self._default.list_definitions()
        return tuple(
            tool for tool in self._default.list_definitions(exposures={"public_agent", "scoped_agent", "admin"})
            if not tool.conversation_only
        )


def build_tools(
    contributions: SessionContributions, stages: ToolStages, results: ToolResults,
    executor: ToolExecutor,
    journal: SessionData, programs: list[ProgramRegistry],
) -> Tools:
    registry = executor.registry
    plugins = contributions.installed.values()
    local_names: set[str] = set()
    for plugin in plugins:
        for handler, capabilities in plugin.local:
            if not handler.local or not capabilities or local_names.intersection(handler.tool_names):
                raise ValueError("会话本地操作需要独立的本地处理器和能力声明")
            local_names.update(handler.tool_names)
        for group in plugin.tools:
            group.register(registry)
        for source in plugin.sources:
            registry.register_source(source)
    if len(programs) > 1:
        raise ValueError("同一预设只能安装一个程序工具注册表")
    if programs:
        if programs[0].name in local_names:
            raise ValueError("程序入口与本地操作重名")
        local_names.add(programs[0].name)
    registry.seal(frozenset(local_names))

    groups = tuple(group for plugin in plugins for group in plugin.tools)
    return Tools(
        binding=contributions.binding, executor=executor, installed=contributions.installed,
        stages=stages, results=results, behaviors=groups,
        local=tuple(item for plugin in plugins for item in plugin.local),
        controls=tuple(control for plugin in plugins for control in plugin.controls),
        programs=programs[0] if programs else None, directory=contributions.directory, journal=journal, prompts=contributions.prompts,
    )


PLUGIN = Plugin(
    host_services=(ToolLimits, ToolHost),
    services=(ToolStages, ToolResults, tool_executor, build_tools),
    collects=(ToolHooks, SpillPolicy, ProgramRegistry),
)
