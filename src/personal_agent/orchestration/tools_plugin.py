"""One preset's tool registry, session bindings and governed batch execution."""

from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from functools import partial
from typing import Protocol

from dishka import AnyOf

from personal_agent.application.conversation.control_tools import ControlTool
from personal_agent.application.conversation.durable_tools import DurableTools
from personal_agent.application.conversation.final_delivery import FinalDelivery
from personal_agent.application.conversation.journal import InMemoryInteractionJournal
from personal_agent.application.conversation.models import (
    ChildToolScope,
    InteractionTrace,
)
from personal_agent.application.conversation.ports import InteractionToolPort
from personal_agent.application.conversation.resource_policy import ResourcePolicy
from personal_agent.application.conversation.service import InteractionChannels
from personal_agent.application.conversation.session_tools import (
    CaptureToolAccess,
    SessionTools,
)
from personal_agent.application.conversation.step_settlement import StepSettlement
from personal_agent.application.conversation.task_context import TaskContext
from personal_agent.application.conversation.tool_batch import BatchWait, ToolBatch
from personal_agent.application.conversation.tool_execution import ToolExecution
from personal_agent.application.conversation.tool_results import ToolResults
from personal_agent.application.conversation.tool_step import (
    CurrentToolCapabilities,
    HistoryResourceCheck,
    ToolDirectory,
    ToolStepHandler,
    ToolStepHandlers,
)
from personal_agent.application.conversation.turn_policy import TurnPolicy
from personal_agent.capabilities.events import CapabilityEvents
from personal_agent.capabilities.tool_hooks import ToolStages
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

from .conversation_tools import (
    CanAsk,
    ControlFactory,
    LocalOperations,
    SessionContributions,
    ToolGroup,
)


class ToolAuthorization(Protocol):
    def authorize(self, definition: ToolDefinition, args: object, context: ToolGatewayContext, *, preset_id: str) -> bool: ...


def tool_executor(
    binding: AgentPreset, events: CapabilityEvents, prompts: PromptCatalog, audit: ToolAuditSink,
    policy: PolicyEngine, recorder: PolicyDecisionRecorder, access: ToolAuthorization,
    workers: ExitStack, registry: ToolRegistry, stages: ToolStages, limits: ToolLimits,
) -> AnyOf[ToolExecutor, InteractionToolPort]:
    # Some contributions require the interaction port before their definitions exist.
    def current(candidate: ToolDefinition) -> bool:
        live = registry.get_definition(candidate.name)
        return live is not None and live.binding == candidate.binding

    gateway = ToolGateway(
        current=current,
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
    stages: ToolStages
    results: ToolResults
    registry: ToolRegistry
    behaviors: tuple[ToolGroup, ...]
    local: tuple[LocalOperations, ...]
    controls: tuple[ControlTool | ControlFactory, ...]
    directory: ToolDirectory | None
    journal: InMemoryInteractionJournal
    prompts: PromptCatalog

    def list_tools(self, *, include_internal: bool) -> tuple[ToolDefinition, ...]:
        if include_internal:
            return self.executor.list_definitions()
        return tuple(
            tool for tool in self.executor.list_definitions(exposures={"public_agent", "scoped_agent", "admin"})
            if not tool.conversation_only
        )

    def permits(self, definition: ToolDefinition) -> bool:
        return self.registry.allows(definition.name) and self.binding.tools.allows(definition.name, definition.group)

    def allows_child(self, scope: ChildToolScope, name: str, args: object) -> bool:
        return any(item.child_grant is not None and name in item.names and item.child_grant(scope, name, args)
                   for item in self.behaviors)

    def bind(
        self, binding: AgentPreset, *, capture: CaptureToolAccess | None, child: bool, resources: ResourcePolicy,
        reconcile: Callable[[InteractionTrace], InteractionTrace],
        channels: InteractionChannels, validate_history: HistoryResourceCheck | None,
        settlement: StepSettlement, delivery: FinalDelivery,
        rounds: TurnPolicy, deferred: BatchWait | None,
    ) -> ToolBatch:
        """Bind one driver. Each projection and dispatch rechecks current permissions."""
        tools = self._session(
            binding, validate_history, channels.can_ask, capture, child=child,
            current=lambda call: task.effective_capabilities(
                run_ref=call.scope.turn_id, source_platform=call.source_platform),
        )
        task = TaskContext(journal=self.journal, tools=tools)
        execution = ToolExecution(
            journal=self.journal, settlement=settlement, tools=tools, stages=self.stages, resources=resources, prompts=self.prompts,
            results=self.results, approval_channel_open=channels.approval_channel_open, policy=rounds,
        )
        return ToolBatch(
            journal=self.journal, settlement=settlement, delivery=delivery, execution=execution, task=task,
            reconcile=reconcile, resources=resources, prompts=self.prompts, deferred=deferred,
        )

    def _session(
        self, binding: AgentPreset, validate_history: HistoryResourceCheck | None,
        can_ask: CanAsk, capture_access: CaptureToolAccess | None, *, child: bool, current: CurrentToolCapabilities,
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
        return SessionTools(
            binding=binding,
            allows=self.registry.allows,
            handlers=registry,
            port=self.executor,
            durable=durable,
            prompts=self.prompts,
            capture_access=capture_access,
            inherits_read_only=inherited,
            batch_guards=tuple((item.names, item.check_batch) for item in behaviors if item.check_batch is not None),
            result_readers=frozenset(name for item in behaviors if item.result_reader for name in item.names),
        )


def build_tools(
    contributions: SessionContributions, stages: ToolStages, results: ToolResults,
    registry: ToolRegistry, executor: ToolExecutor,
    journal: InMemoryInteractionJournal,
) -> Tools:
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
    registry.seal(frozenset(local_names))

    groups = tuple(group for plugin in plugins for group in plugin.tools)
    return Tools(
        binding=contributions.binding, executor=executor, stages=stages, results=results, registry=registry, behaviors=groups,
        local=tuple(item for plugin in plugins for item in plugin.local),
        controls=tuple(control for plugin in plugins for control in plugin.controls),
        directory=contributions.directory, journal=journal, prompts=contributions.prompts,
    )
