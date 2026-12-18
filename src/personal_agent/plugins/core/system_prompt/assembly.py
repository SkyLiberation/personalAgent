"""Assemble one decision's instructions from the same visible actions as its tool declaration."""

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Literal

from personal_agent.application.conversation.analysis_tasks import TaskHistorySource
from personal_agent.application.conversation.history_models import (
    HistoryNode,
    PromptLayout,
    PromptSpan,
)
from personal_agent.application.conversation.model_actions import (
    model_visible_capability_policy,
)
from personal_agent.application.conversation.models import (
    EffectiveCapabilities,
    InteractionTrace,
)
from personal_agent.application.conversation.plan_mode import direct_user_task
from personal_agent.application.conversation.todo import TodoSnapshot
from personal_agent.application.conversation.todo_tools import (
    render_todo_recovery,
    todo_history_node,
)
from personal_agent.capabilities.contracts.model import (
    ModelActionDefinition,
    StructuredModelRequest,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.prompt_registry import PromptCatalog, PromptSpec
from personal_agent.kernel.subscriptions import Bindings

from .sections import PromptContext, PromptProvider, RenderedSections, render_sections


@dataclass(frozen=True, slots=True)
class PromptContent:
    content: str
    version: str
    policy_chars: int
    step_text: str
    step_versions: tuple[str, ...]

    @classmethod
    def restore(cls, request: StructuredModelRequest, layout: PromptLayout, policy_chars: int) -> "PromptContent":
        def message(index: int, role: str) -> str:
            if index < len(request.messages):
                item = request.messages[index]
                if item.get("role") == role and isinstance(item.get("content"), str):
                    return item["content"]
            raise ValueError("原请求缺少指定角色的提示消息")

        text = ""
        if (span := layout.context) is not None:
            text = message(span.index, "user")[span.start:span.start + span.length]
            if len(text) != span.length or canonical_digest(text) != span.digest:
                raise ValueError("步骤提示位置与原请求不符")
        return cls(message(0, "system"), layout.system_version, policy_chars, text, layout.step_versions)


@dataclass(frozen=True, slots=True)
class PromptAssembly:
    context: PromptContext
    guidance_actions: tuple[ModelActionDefinition, ...]
    primary: PromptSpec
    rendered: PromptContent


@dataclass(frozen=True, slots=True)
class StepMessage:
    role: Literal["user", "system"]
    content: str
    source: HistoryNode | None


class SystemPrompt:
    """One deployment's prompt bindings. Only root drivers see temporary registrations."""

    def __init__(self, catalog: PromptCatalog) -> None:
        self._catalog = catalog
        self._providers: Bindings[PromptProvider] | None = Bindings()

    def close(self) -> None:
        self._providers = None

    def _active(self) -> Bindings[PromptProvider]:
        providers = self._providers
        if providers is None:
            raise RuntimeError("系统提示服务已关闭")
        return providers

    @contextmanager
    def bind(self, provider: PromptProvider) -> Iterator[None]:
        if not isinstance(provider, PromptProvider):
            raise TypeError("临时提示须通过 PromptProvider 注册")
        with self._active().bind(provider):
            yield

    def for_driver(
        self, binding: AgentPreset, providers: tuple[PromptProvider, ...], *, member: bool,
        entry: Callable[[InteractionTrace], PromptSpec | None],
        wrapup_notice: Callable[[InteractionTrace], PromptSpec | None],
    ) -> "DriverPrompt":
        def snapshot() -> tuple[PromptProvider, ...]:
            temporary = self._active()
            return providers if member else (*providers, *temporary)

        return DriverPrompt(self._catalog, binding, entry, wrapup_notice, snapshot)


@dataclass(frozen=True, slots=True)
class DriverPrompt:
    """Resolve this driver's preset and host providers against one captured tool step."""

    catalog: PromptCatalog
    binding: AgentPreset
    entry: Callable[[InteractionTrace], PromptSpec | None]
    wrapup_notice: Callable[[InteractionTrace], PromptSpec | None]
    snapshot: Callable[[], tuple[PromptProvider, ...]]

    def capture(self, trace: InteractionTrace) -> "PromptStep":
        step = trace.preparing_model_step
        if step is None or trace.agent_binding != self.binding:
            raise ValueError("提示缺少匹配的预设或准备步骤")
        providers = tuple(p for p in self.snapshot() if p.matches(trace.turn_scope))
        return PromptStep(self, trace.turn_scope, step.invocation_id, providers, self.entry(trace))

    def recover(self, trace: InteractionTrace, request: StructuredModelRequest) -> "PromptStep":
        original = trace.pending_main_decision
        if (trace.agent_binding != self.binding or original is None or original.prepared_composition is None
                or original.history is None or original.history.prompt is None):
            raise ValueError("窗口恢复缺少原步骤的提示绑定")
        layout = original.history.prompt
        content = PromptContent.restore(request, layout, original.prepared_composition.capability_projection_chars)
        return PromptStep(self, trace.turn_scope, original.invocation_id, (), None, restored=(layout, content))


@dataclass(slots=True)
class PromptStep:
    """One reservation, including capacity probes. Registered calls only read their original."""

    driver: DriverPrompt
    scope: ExecutionScope
    invocation_id: str
    providers: tuple[PromptProvider, ...]
    entry: PromptSpec | None
    restored: tuple[PromptLayout, PromptContent] | None = None
    _sections: tuple[PromptContext, RenderedSections] | None = None

    @property
    def catalog(self) -> PromptCatalog:
        return self.driver.catalog

    def assemble(self, trace: InteractionTrace, capabilities: EffectiveCapabilities,
                 definitions: tuple[ModelActionDefinition, ...], *, test_mode: bool,
                 wrapup: bool, exhausted: bool) -> PromptAssembly:
        current = trace.pending_main_decision if self.restored else trace.preparing_model_step
        if (trace.agent_binding != self.driver.binding or trace.turn_scope != self.scope
                or current is None or current.invocation_id != self.invocation_id):
            raise PermissionError("提示与当前步骤绑定不符")
        guidance_actions = () if exhausted else definitions
        context = PromptContext.project(trace, capabilities, guidance_actions, test_mode=test_mode,
                                        wrapup=wrapup, exhausted=exhausted)
        primary = self.catalog.get("conversation.action")
        if self.restored:
            layout, content = self.restored
            if context.visibility() != layout.visibility:
                raise ValueError("窗口恢复不能改变原请求的提示可见范围")
        else:
            content = self._render(primary, context, capabilities, definitions)
        return PromptAssembly(context, guidance_actions, primary, content)

    def _render(self, primary: PromptSpec, context: PromptContext, capabilities: EffectiveCapabilities,
                definitions: tuple[ModelActionDefinition, ...]) -> PromptContent:
        task = self.catalog.get("conversation.analysis.direct_task")
        test = self.catalog.get("conversation.test_mode") if context.test_mode else None
        policy = model_visible_capability_policy(capabilities, definitions=definitions, prompts=self.catalog)
        head = primary.render(research_entry=self.entry.template if self.entry else "", projection=policy) + task.template
        if self._sections is None or self._sections[0] != context:
            names = {item.name for item in (primary, task, self.entry, test) if item is not None}
            self._sections = context, render_sections(self.providers, context, names)
        sections = self._sections[1]
        instructions = sections.system if test is None else (*sections.system, test)
        return PromptContent(
            content="\n\n".join([head, *(block.template for block in instructions)]),
            version="+".join(block.version for block in (primary, task, *instructions)),
            policy_chars=len(policy), step_text="\n\n".join(block.template for block in sections.context),
            step_versions=sections.versions,
        )

    def step_messages(
        self, assembly: PromptAssembly, trace: InteractionTrace,
        *, todo: TodoSnapshot | None, history: TaskHistorySource, plan_review_visible: bool, position: int,
    ) -> tuple[tuple[StepMessage, ...], tuple[str, ...], PromptLayout]:
        """Restore missing state after history selection. Keep original source coordinates."""
        context = assembly.context
        notices, versions, plan_source = self._notices(trace, context, plan_review_visible)
        sections = []
        todo_source = None
        if todo is not None and not context.test_mode:
            sections.append(render_todo_recovery(todo, prompts=self.catalog))
            versions.append(self.catalog.get("conversation.todo.recovery").version)
            todo_source = todo_history_node(todo, trace, history)
        span = None
        rendered = assembly.rendered
        if text := rendered.step_text:
            span = PromptSpan(index=position, start=sum(len(item) + 2 for item in sections),
                              length=len(text), digest=canonical_digest(text))
            sections.append(text)
        versions.extend(rendered.step_versions)
        if context.exhausted:
            feedback = self.catalog.get("conversation.context.tool_calls_exhausted")
            sections.append(feedback.template)
            versions.append(feedback.version)
        messages = []
        if sections:
            messages.append(StepMessage("user", "\n\n".join(sections), todo_source))
        if notices:
            messages.append(StepMessage("system", "\n\n".join(notices), plan_source))
        layout = PromptLayout(visibility=context.visibility(), system_version=rendered.version,
                              step_versions=rendered.step_versions, context=span)
        return tuple(messages), tuple(versions), layout

    def _notices(
        self, trace: InteractionTrace, context: PromptContext, plan_review_visible: bool,
    ) -> tuple[list[str], list[str], HistoryNode | None]:
        notices: list[str] = []
        versions: list[str] = []
        source = None
        if context.wrapup and (notice := self.driver.wrapup_notice(trace)) is not None:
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
