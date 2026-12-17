"""The complete input and output visible to a Conversation prompt provider."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Self

from pydantic import BaseModel, ConfigDict, model_validator

from personal_agent.capabilities.contracts.model import ModelActionDefinition, ToolStepHandlerKey
from personal_agent.kernel.contracts.tool import PluginName
from personal_agent.kernel.prompt_registry import PromptSpec

if TYPE_CHECKING:
    from .models import EffectiveCapabilities, ExecutionRestriction, InteractionTrace


@dataclass(frozen=True, slots=True)
class PromptContext:
    """Read-only step facts. Never expose the journal, mutable schemas or dispatch bindings."""

    preset: PluginName
    reserved_at: datetime | None
    member: bool
    planning: bool
    restrictions: frozenset[ExecutionRestriction]
    test_mode: bool
    wrapup: bool
    exhausted: bool
    actions: frozenset[str]
    handlers: frozenset[ToolStepHandlerKey]
    notes: tuple[tuple[ToolStepHandlerKey, str], ...]

    def notes_for(self, handler: ToolStepHandlerKey) -> tuple[str, ...]:
        return tuple(note for key, note in self.notes if key == handler)

    @classmethod
    def project(cls, trace: InteractionTrace, capabilities: EffectiveCapabilities,
                actions: tuple[ModelActionDefinition, ...], *, test_mode: bool,
                wrapup: bool, exhausted: bool) -> Self:
        visible = {
            (branch.target_name, branch.handler_key)
            for action in actions for branch in action.tool_branches if branch.handler_key is not None
        }
        return cls(
            reserved_at=trace.preparing_model_step.reserved_at if trace.preparing_model_step else None,
            preset=trace.agent_binding.id, member=trace.input_source is not None and trace.input_source.kind == "delegated",
            planning=trace.plan_mode is not None and trace.plan_mode.active,
            restrictions=trace.execution_restrictions, test_mode=test_mode, wrapup=wrapup, exhausted=exhausted,
            actions=frozenset(action.target_name for action in actions),
            handlers=frozenset(key for _, key in visible),
            notes=tuple((tool.handler_key, tool.step_note) for tool in capabilities.tools
                        if tool.handler_key is not None and (tool.name, tool.handler_key) in visible and tool.step_note),
        )


class PromptParts(BaseModel):
    """A provider's literal, independently versioned instructions and step-local information."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    order: int = 0
    system: tuple[PromptSpec, ...] = ()
    context: tuple[PromptSpec, ...] = ()
    related_versions: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_sections(self) -> Self:
        for block in (*self.system, *self.context):
            if not all(isinstance(value, str) and value.strip() for value in (block.name, block.version, block.template)):
                raise ValueError("提示区块必须提供名称、版本和正文")
        if any(not version.strip() for version in self.related_versions):
            raise ValueError("关联模板必须提供版本")
        return self
