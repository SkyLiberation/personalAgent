"""The complete input and output visible to a Conversation prompt provider."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from string import Formatter
from typing import TYPE_CHECKING, Literal, Self

from personal_agent.capabilities.contracts.model import (
    ModelActionDefinition,
    ModelSelection,
    ToolStepHandlerKey,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
    SessionId,
    TurnId,
)
from personal_agent.kernel.contracts.tool import PluginName
from personal_agent.kernel.contracts.prompt import PromptSpec

if TYPE_CHECKING:
    from personal_agent.application.conversation.models import (
        EffectiveCapabilities,
        ExecutionRestriction,
        InteractionTrace,
    )


@dataclass(frozen=True, slots=True)
class PromptContext:
    """Read-only step facts. Never expose the journal, mutable schemas or dispatch bindings."""

    preset: PluginName
    model: ModelSelection | None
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
        step = trace.preparing_model_step
        pending = trace.pending_main_decision
        binding = step.binding if step else pending.step_binding if pending else None
        return cls(
            model=binding.selection if binding else None,
            reserved_at=step.reserved_at if step else None,
            preset=trace.agent_binding.id, member=trace.input_source is not None and trace.input_source.kind == "delegated",
            planning=trace.plan_mode is not None and trace.plan_mode.active,
            restrictions=trace.execution_restrictions, test_mode=test_mode, wrapup=wrapup, exhausted=exhausted,
            actions=frozenset(action.target_name for action in actions),
            handlers=frozenset(key for _, key in visible),
            notes=tuple((tool.handler_key, tool.step_note) for tool in capabilities.tools
                        if tool.handler_key is not None and (tool.name, tool.handler_key) in visible and tool.step_note),
        )

    def visibility(self) -> str:
        """The clock is a frozen input, not an authorization or capability."""
        return canonical_digest((
            self.preset, self.member, self.planning, sorted(self.restrictions), self.test_mode,
            self.wrapup, self.exhausted, sorted(self.actions), sorted(self.handlers), self.notes,
            self.model.model_dump(mode="json") if self.model else None,
        ))


Condition = Callable[[PromptContext], bool]


@dataclass(frozen=True, slots=True)
class PromptVariable:
    name: str
    value: str | Callable[[PromptContext], str]

    def __post_init__(self) -> None:
        if not self.name.isidentifier() or not (isinstance(self.value, str) or callable(self.value)):
            raise ValueError("提示变量需要有效名称与字符串或求值函数")

    def resolve(self, context: PromptContext) -> str:
        text = self.value(context) if callable(self.value) else self.value
        if not isinstance(text, str):
            raise TypeError(f"提示变量 {self.name} 必须返回字符串")
        return text


@dataclass(frozen=True, slots=True)
class PromptSection:
    """Only explicitly parameterized templates are interpolated. Values are always literal."""

    spec: PromptSpec
    target: Literal["system", "context"] = "system"
    order: int = 0
    variables: tuple[PromptVariable, ...] = ()
    when: Condition | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.spec, PromptSpec) or not all(
            isinstance(value, str) and value.strip() for value in (self.spec.name, self.spec.version, self.spec.template)
        ):
            raise ValueError("提示区块必须提供名称、版本和正文")
        if self.target not in ("system", "context") or type(self.order) is not int:
            raise ValueError("无效的提示分区或顺序")
        if self.when is not None and not callable(self.when):
            raise TypeError("区块条件必须是函数")
        if not isinstance(self.variables, tuple) or any(not isinstance(v, PromptVariable) for v in self.variables):
            raise TypeError("提示变量须为 PromptVariable 元组")
        if self.variables:
            names = {v.name for v in self.variables}
            fields = set()
            for _, name, fmt, conversion in Formatter().parse(self.spec.template):
                if name is not None:
                    if fmt or conversion or not name.isidentifier():
                        raise ValueError("提示模板只允许具名变量")
                    fields.add(name)
            if len(names) != len(self.variables) or fields != names:
                raise ValueError(f"提示区块 {self.spec.name} 的变量重复或与模板不符")

    def render(self, context: PromptContext) -> PromptSpec:
        if not self.variables:
            return self.spec
        text = self.spec.render(**{v.name: v.resolve(context) for v in self.variables})
        if not text.strip():
            raise ValueError(f"提示区块 {self.spec.name} 的正文为空")
        return replace(self.spec, template=text)


@dataclass(frozen=True, slots=True)
class PromptProvider:
    """A preset contribution or a scoped, temporary root contribution."""

    sections: tuple[PromptSection, ...]
    related_versions: tuple[str, ...] = ()
    when: Condition | None = None
    principal: AuthenticatedPrincipal | None = None
    session_id: SessionId | None = None
    turn_id: TurnId | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.sections, tuple) or not self.sections or any(
            not isinstance(section, PromptSection) for section in self.sections
        ):
            raise TypeError("提示提供方须声明非空 PromptSection 元组")
        if not isinstance(self.related_versions, tuple) or any(
            not isinstance(v, str) or not v.strip() for v in self.related_versions
        ):
            raise ValueError("关联模板必须提供版本")
        if self.when is not None and not callable(self.when):
            raise TypeError("提供方条件必须是函数")

    def matches(self, scope: ExecutionScope) -> bool:
        return ((self.principal is None or self.principal == scope.principal)
                and (self.session_id is None or self.session_id == scope.session_id)
                and (self.turn_id is None or self.turn_id == scope.turn_id))

    def narrows(self, other: PromptProvider) -> bool:
        # Both have already matched the same turn. Never trade a principal filter for a session filter.
        fields = ("principal", "session_id", "turn_id")
        return {k for k in fields if getattr(self, k) is not None} > {k for k in fields if getattr(other, k) is not None}


@dataclass(frozen=True, slots=True)
class RenderedSections:
    system: tuple[PromptSpec, ...]
    context: tuple[PromptSpec, ...]
    versions: tuple[str, ...]


def render_sections(
    providers: tuple[PromptProvider, ...], context: PromptContext, reserved: set[str],
) -> RenderedSections:
    """Validate the entire scope chain before running any variable provider."""
    owners: dict[str, list[PromptProvider]] = {}
    selected: dict[str, tuple[int, PromptSection]] = {}
    active: list[tuple[int, PromptProvider]] = []
    for index, provider in enumerate(providers):
        if provider.when is not None and not provider.when(context):
            continue
        active.append((index, provider))
        for section in provider.sections:
            if section.when is not None and not section.when(context):
                continue
            name = section.spec.name
            if name in reserved:
                raise ValueError(f"重复的提示区块 {name}")
            chain = owners.setdefault(name, [])
            for other in chain:
                if not (provider.narrows(other) or other.narrows(provider)):
                    raise ValueError(f"重复的提示区块 {name}")
            chain.append(provider)
            if name in selected:
                prior, previous = selected[name]
                if previous.target != section.target:
                    raise ValueError(f"提示区块 {name} 不能改变分区")
                if providers[prior].narrows(provider):
                    continue
                del selected[name]  # Preserve the winning declaration's place among equal priorities.
            selected[name] = index, section

    system, local, versions = [], [], []
    for index, section in sorted(selected.values(), key=lambda item: item[1].order):
        block = section.render(context)
        if section.target == "system":
            system.append(block)
        else:
            local.append(block)
            versions.append((section.order, index, block.version))
    # Skill notices retain their provider's position even when the catalog is hidden.
    for index, provider in active:
        if provider.related_versions:
            order = max(section.order for section in provider.sections)
            versions.extend((order, index, version) for version in provider.related_versions)
    versions.sort(key=lambda item: item[:2])
    return RenderedSections(tuple(system), tuple(local), tuple(version for _, _, version in versions))
