"""Bind model steps to the registered Conversation behaviors they declare."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from pydantic import JsonValue

from personal_agent.capabilities.contracts.model import (
    ModelActionDefinition,
    ModelToolBranch,
    ToolStepHandlerKey,
)
from personal_agent.kernel.contracts.background import CompletionNotice
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool import ConversationToolGroup
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.prompt_registry import PromptCatalog

from .control_tools import ControlTool, ControlToolCall
from .interaction_views import ApprovalRequest
from .models import (
    ActionObservation,
    DecisionFeedback,
    EffectiveCapabilities,
    EffectiveToolCapability,
    InteractionTrace,
    ToolCallProposal,
)
from .skills import PublishedSkillScripts
from .todo import TodoItemRef
from .tool_requests import DIRECT_BRANCH, ActionProjection, ToolRequestCompiler

if TYPE_CHECKING:
    from .model_history import HistoryFeedback, HistoryReaders


@dataclass(frozen=True, slots=True)
class ToolStepCall:
    action: ToolCallProposal
    scope: ExecutionScope
    source_platform: str
    origin: ModelToolOrigin


@dataclass(frozen=True, slots=True)
class ToolPresentation:
    payload: dict[str, Any]
    fallback_data: dict[str, JsonValue] | None = None
    text_prefix: str | None = None
    skill_scripts: PublishedSkillScripts | None = None
    consumed_notice: CompletionNotice | None = None


@dataclass(frozen=True, slots=True)
class ToolStepHandler:
    key: ToolStepHandlerKey
    tool_names: frozenset[str] = frozenset()
    project: Callable[[EffectiveToolCapability, InteractionTrace, str], EffectiveToolCapability | None] | None = None
    admit: Callable[[ToolStepCall], DecisionFeedback | None] | None = None
    execute: Callable[[ToolStepCall], ActionObservation | DecisionFeedback] | None = None
    present: Callable[[ToolStepCall, dict[str, Any]], ToolPresentation] | None = None
    prepare_approval: Callable[[ToolStepCall, InteractionTrace, int, bool, TodoItemRef | None], ApprovalRequest] | None = None
    local: bool = False
    repeatable_in_batch: bool = False
    history_feedback: Callable[[], HistoryFeedback] | None = None
    control: ControlTool | None = None


@dataclass(frozen=True, slots=True)
class ToolStep:
    definitions: tuple[ModelActionDefinition, ...]
    prompts: PromptCatalog
    projections: Mapping[str, ActionProjection]

    def select(self, definition: ModelActionDefinition,
               payload: dict[str, Any]) -> tuple[ModelToolBranch, ToolRequestCompiler | None]:
        if not any(sealed is definition for sealed in self.definitions):
            raise ValueError("Tool action does not belong to the recorded step")
        branches = definition.tool_branches
        owner = self.projections.get(definition.target_name)
        if owner is None:
            if len(branches) == 1 and branches[0].key == DIRECT_BRANCH and not branches[0].path_roots:
                return branches[0], None
            raise ValueError("原步骤的工具分支提供方已不可用")
        branch, compiler = owner.select(definition, payload)
        if branch not in branches or self.projections.get(branch.target_name) is not owner:
            raise ValueError("工具分支不属于原步骤的投影")
        return branch, compiler

    def bind(self, definition: ModelActionDefinition, arguments: dict[str, Any]) -> tuple[ModelToolBranch, dict[str, Any]]:
        branch, compiler = self.select(definition, arguments)
        return branch, compiler(arguments, self.prompts) if compiler is not None else arguments


LocalCapability = tuple[ConversationToolGroup, Callable[[InteractionTrace, str], EffectiveToolCapability | None]]


@dataclass(frozen=True, slots=True)
class ToolDirectory:
    handler: Callable[[CurrentToolCapabilities], ToolStepHandler]
    project: Callable[
        [Iterable[EffectiveToolCapability], Iterable[ActionObservation], Callable[[str], bool]], EffectiveCapabilities
    ]


class ToolStepHandlers:
    def __init__(self, handlers: tuple[ToolStepHandler, ...], *,
                 projections: dict[str, ActionProjection],
                 directory: ToolDirectory | None, current: Callable[[ToolStepCall], EffectiveCapabilities],
                 local_capabilities: tuple[LocalCapability, ...]) -> None:
        self.projections = MappingProxyType(projections)
        self.directory = directory
        self.loader = directory.handler(current) if directory else None
        if self.loader is not None:
            handlers = (self.loader, *handlers)
        self.history_readers: HistoryReaders = tuple((item.tool_names, item.history_feedback)
                                                     for item in handlers if item.history_feedback is not None)
        self._handlers = {item.key: item for item in handlers}
        self._local_capabilities = local_capabilities
        self._declared_tools = {name: item for item in handlers for name in item.tool_names}
        if len(self._handlers) != len(handlers):
            raise ValueError("Duplicate Conversation tool handler")
        if len(self._declared_tools) != sum(len(item.tool_names) for item in handlers):
            raise ValueError("Multiple Conversation handlers own the same tool")

    def control_definitions(self, trace: InteractionTrace) -> tuple[ModelActionDefinition, ...]:
        return tuple(control.definition for handler in self._handlers.values()
                     if (control := handler.control) is not None and control.available(trace))

    def resolve_control(self, key: ToolStepHandlerKey) -> ControlTool | None:
        handler = self.resolve(key)
        return handler.control if handler is not None else None

    def bind_control(self, definition: ModelActionDefinition, call_id: str,
                     payload: dict[str, Any], *, settled: bool) -> ControlToolCall:
        binding = definition.control
        control = self.resolve_control(binding.handler_key) if binding is not None else None
        if control is None or control.definition != definition:
            raise ValueError("Original Conversation control binding is unavailable")
        if settled:
            return ControlToolCall(call_id, definition.name, control.key, None, control.review_in_order)
        return control.bind(call_id, payload)

    @property
    def repeatable_tools(self) -> frozenset[str]:
        return frozenset(name for name, handler in self._declared_tools.items() if handler.repeatable_in_batch)

    def project(self, tool: EffectiveToolCapability, trace: InteractionTrace,
                source_platform: str) -> EffectiveToolCapability | None:
        handler = self._declared_tools.get(tool.name)
        if handler is None:
            return tool
        if handler.project is not None:
            tool = handler.project(tool, trace, source_platform)
        return tool.model_copy(update={"handler_key": handler.key}) if tool is not None else None

    def local_capabilities(self, trace: InteractionTrace, source_platform: str) -> Iterable[tuple[ConversationToolGroup, EffectiveToolCapability]]:
        for group, contribute in self._local_capabilities:
            if (tool := contribute(trace, source_platform)) is not None:
                yield group, tool

    def resolve(self, key: ToolStepHandlerKey | None) -> ToolStepHandler | None:
        return self._handlers.get(key) if key is not None else None

    def capture(self, definitions: tuple[ModelActionDefinition, ...], *, prompts: PromptCatalog) -> ToolStep:
        """Only declare actions whose sealed branches can all be handled."""
        if len({definition.name for definition in definitions}) != len(definitions):
            raise ValueError("Duplicate actions in Conversation tool step")
        available = tuple(definition for definition in definitions if all(
            branch.handler_key is None or self.resolve(branch.handler_key) is not None
            for branch in definition.tool_branches
        ) and (definition.control is None or self.resolve_control(definition.control.handler_key) is not None))
        return ToolStep(available, prompts, self.projections)


CurrentToolCapabilities = Callable[[ToolStepCall], EffectiveCapabilities]
HistoryResourceCheck = Callable[[InteractionTrace, ResourceRef], None]
