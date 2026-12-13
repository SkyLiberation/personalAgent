"""Bind model steps to the registered Conversation behaviors they declare."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import JsonValue

from personal_agent.capabilities.contracts.model import ModelActionDefinition, ModelToolBranch, ToolStepHandlerKey
from personal_agent.kernel.contracts.background import CompletionNotice
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool import ConversationToolGroup
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.prompt_registry import PromptCatalog

from .control_tools import ControlTool, ControlToolCall
from .interaction_views import ApprovalRequest
from .mcp_loading import MCPToolDirectory
from .model_actions import bind_tool_call, model_visible_capability_policy
from .models import (
    ActionObservation,
    DecisionFeedback,
    EffectiveCapabilities,
    EffectiveToolCapability,
    InteractionTrace,
    ToolCallProposal,
)
from .skills import PublishedSkillScripts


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
    prepare_approval: Callable[[ToolStepCall, InteractionTrace, int, bool, str | None], ApprovalRequest] | None = None
    local: bool = False
    repeatable_in_batch: bool = False
    system_guidance: Callable[[], tuple[str, str]] | None = None
    control: ControlTool | None = None


@dataclass(frozen=True, slots=True)
class ToolStep:
    definitions: tuple[ModelActionDefinition, ...]
    prompts: PromptCatalog
    guidance: tuple[tuple[str, tuple[str, ...]], ...] = ()
    system_guidance: tuple[tuple[str, str], ...] = ()

    def capability_policy(self, capabilities: EffectiveCapabilities) -> str:
        return model_visible_capability_policy(capabilities, definitions=self.definitions, prompts=self.prompts)

    def bind(self, definition: ModelActionDefinition, arguments: dict[str, Any]) -> tuple[ModelToolBranch, dict[str, Any]]:
        if not any(sealed is definition for sealed in self.definitions):
            raise ValueError("Tool action does not belong to the recorded step")
        return bind_tool_call(definition, arguments, prompts=self.prompts)


ToolGuidance = Callable[[EffectiveCapabilities, tuple[ModelActionDefinition, ...]], tuple[str, tuple[str, ...]]]
ActionGuide = Callable[[tuple[ModelActionDefinition, ...]], tuple[tuple[str, str], ...]]
LocalCapability = tuple[ConversationToolGroup, Callable[[InteractionTrace, str], EffectiveToolCapability | None]]


class ToolLoader(Protocol):
    """A loader declares directories, guides selection and rechecks current access."""

    def handler(self, current: Callable[[ToolStepCall], EffectiveCapabilities]) -> ToolStepHandler: ...

    def project(self, tools: Iterable[EffectiveToolCapability], observations: Iterable[ActionObservation]
                ) -> tuple[tuple[EffectiveToolCapability, ...], tuple[MCPToolDirectory, ...]]: ...

    def guidance(self, capabilities: EffectiveCapabilities, actions: tuple[ModelActionDefinition, ...]
                 ) -> tuple[str, tuple[str, ...]]: ...


class ToolStepHandlers:
    def __init__(self, handlers: tuple[ToolStepHandler, ...], *,
                 guides: tuple[ToolGuidance, ...], action_guides: tuple[ActionGuide, ...],
                 loader: ToolLoader, current: Callable[[ToolStepCall], EffectiveCapabilities],
                 local_capabilities: tuple[LocalCapability, ...]) -> None:
        self.loader = loader.handler(current)
        handlers = (self.loader, *handlers)
        self._handlers = {item.key: item for item in handlers}
        self._guides = (*guides, loader.guidance)
        self._action_guides = action_guides
        self.project_loaders = loader.project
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
                     payload: dict[str, Any]) -> ControlToolCall:
        binding = definition.control
        control = self.resolve_control(binding.handler_key) if binding is not None else None
        if control is None or control.definition != definition:
            raise ValueError("Original Conversation control binding is unavailable")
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

    def capture(self, definitions: tuple[ModelActionDefinition, ...], capabilities: EffectiveCapabilities, *,
                prompts: PromptCatalog, guidance_enabled: bool) -> ToolStep:
        """Only declare actions whose sealed branches can all be handled."""
        if len({definition.name for definition in definitions}) != len(definitions):
            raise ValueError("Duplicate actions in Conversation tool step")
        available = tuple(definition for definition in definitions if all(
            branch.handler_key is None or self.resolve(branch.handler_key) is not None
            for branch in definition.tool_branches
        ) and (definition.control is None or self.resolve_control(definition.control.handler_key) is not None))
        visible = available if guidance_enabled else ()
        visible_handlers = {branch.handler_key for action in visible for branch in action.tool_branches}
        system_guidance = tuple(
            handler.system_guidance() for handler in self._handlers.values()
            if handler.key in visible_handlers and handler.system_guidance is not None
        )
        if visible:
            system_guidance += tuple(item for guide in self._action_guides for item in guide(visible))
        return ToolStep(available, prompts, tuple(guide(capabilities, visible) for guide in self._guides),
                        system_guidance=system_guidance)


CurrentToolCapabilities = Callable[[ToolStepCall], EffectiveCapabilities]
HistoryResourceCheck = Callable[[InteractionTrace, ResourceRef], None]
