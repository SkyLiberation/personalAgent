"""Assemble one decision's instructions from the same visible actions as its tool declaration."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from personal_agent.capabilities.contracts.model import ModelActionDefinition
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.prompt_registry import PromptCatalog, PromptSpec

from .analysis_tasks import TaskHistorySource
from .history_models import HistoryNode
from .model_actions import model_visible_capability_policy
from .models import EffectiveCapabilities, InteractionTrace
from .plan_mode import direct_user_task
from .prompt_sections import PromptContext, PromptParts
from .todo import TodoSnapshot
from .todo_tools import render_todo_recovery, todo_history_node


@dataclass(frozen=True, slots=True)
class PromptAssembly:
    context: PromptContext
    guidance_actions: tuple[ModelActionDefinition, ...]
    primary: PromptSpec
    content: str
    version: str
    policy_chars: int
    step_sections: tuple[str, ...]
    step_versions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class StepMessage:
    role: Literal["user", "system"]
    content: str
    source: HistoryNode | None


@dataclass(frozen=True, slots=True)
class PromptSources:
    """Callbacks bound to exactly one driver and its scoped extensions."""

    entry: Callable[[InteractionTrace], PromptSpec | None]
    wrapup_notice: Callable[[InteractionTrace], PromptSpec | None]
    collect: Callable[[ExecutionScope, PromptContext], list[PromptParts]]


@dataclass(frozen=True, slots=True)
class SystemPrompt:
    catalog: PromptCatalog

    def assemble(self, sources: PromptSources, trace: InteractionTrace, capabilities: EffectiveCapabilities,
                 definitions: tuple[ModelActionDefinition, ...], *, test_mode: bool,
                 wrapup: bool, exhausted: bool) -> PromptAssembly:
        guidance_actions = () if exhausted else definitions
        context = PromptContext.project(trace, capabilities, guidance_actions, test_mode=test_mode,
                                        wrapup=wrapup, exhausted=exhausted)
        primary = self.catalog.get("conversation.action")
        task = self.catalog.get("conversation.analysis.direct_task")
        entry = sources.entry(trace)
        test = self.catalog.get("conversation.test_mode") if context.test_mode else None
        policy = model_visible_capability_policy(capabilities, definitions=definitions, prompts=self.catalog)
        head = primary.render(research_entry=entry.template if entry else "", projection=policy) + task.template
        names = {item.name for item in (primary, task, entry, test) if item is not None}
        instructions = []
        sections = []
        versions = []
        # Stable sort preserves preset declaration order among equal priorities.
        for parts in sorted(sources.collect(trace.turn_scope, context), key=lambda item: item.order):
            for block in (*parts.system, *parts.context):
                if block.name in names:
                    raise ValueError(f"重复的提示区块 {block.name}")
                names.add(block.name)
            instructions.extend(parts.system)
            sections.extend(block.template for block in parts.context)
            versions.extend(block.version for block in parts.context)
            versions.extend(parts.related_versions)
        if test is not None:
            instructions.append(test)
        return PromptAssembly(
            context=context, guidance_actions=guidance_actions, primary=primary,
            content="\n\n".join([head, *(block.template for block in instructions)]),
            version="+".join(block.version for block in (primary, task, *instructions)),
            policy_chars=len(policy), step_sections=tuple(sections), step_versions=tuple(versions),
        )

    def step_messages(
        self, sources: PromptSources, assembly: PromptAssembly, trace: InteractionTrace,
        *, todo: TodoSnapshot | None, history: TaskHistorySource, plan_review_visible: bool,
    ) -> tuple[tuple[StepMessage, ...], tuple[str, ...]]:
        """Restore missing state after history selection. Keep original source coordinates."""
        context = assembly.context
        notices, versions, plan_source = self._notices(sources, trace, context, plan_review_visible)
        sections = []
        todo_source = None
        if todo is not None and not context.test_mode:
            sections.append(render_todo_recovery(todo, prompts=self.catalog))
            versions.append(self.catalog.get("conversation.todo.recovery").version)
            todo_source = todo_history_node(todo, trace, history)
        sections.extend(assembly.step_sections)
        versions.extend(assembly.step_versions)
        if context.exhausted:
            feedback = self.catalog.get("conversation.context.tool_calls_exhausted")
            sections.append(feedback.template)
            versions.append(feedback.version)
        messages = []
        if sections:
            messages.append(StepMessage("user", "\n\n".join(sections), todo_source))
        if notices:
            messages.append(StepMessage("system", "\n\n".join(notices), plan_source))
        return tuple(messages), tuple(versions)

    def _notices(
        self, sources: PromptSources, trace: InteractionTrace, context: PromptContext, plan_review_visible: bool,
    ) -> tuple[list[str], list[str], HistoryNode | None]:
        notices: list[str] = []
        versions: list[str] = []
        source = None
        if context.wrapup and (notice := sources.wrapup_notice(trace)) is not None:
            notices.append(notice.template)
            versions.append(notice.version)
        if context.restrictions:
            spec = self.catalog.get("conversation.execution_restriction.active")
            notices.append(spec.render(mode=", ".join(sorted(context.restrictions))))
            versions.append(spec.version)
        if context.planning:
            interactive = direct_user_task(trace) and not context.test_mode
            spec = self.catalog.get("conversation.plan_mode.active" if interactive else "conversation.plan_mode.no_channel")
            notices.append(spec.template)
            versions.append(spec.version)
        plan = trace.plan_mode
        if plan is not None and plan.reviews and not plan_review_visible:
            review = plan.reviews[-1]
            decision = plan.decisions[-1] if plan.decisions else None
            current = decision if decision is not None and decision.revision == review.revision else None
            payload = {"plan": review.model_dump(mode="json"),
                       "decision": current.model_dump(mode="json") if current is not None else None}
            spec = self.catalog.get("conversation.plan_mode.review_context")
            notices.append(spec.render(review=json.dumps(payload, ensure_ascii=False)))
            versions.append(spec.version)
            source = HistoryNode(turn_id=trace.turn_id, kind="result", step_no=review.step_no, call_id=review.call_id)
        return notices, versions, source
