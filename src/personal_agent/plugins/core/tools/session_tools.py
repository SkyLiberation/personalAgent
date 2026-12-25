"""One conversation's tool surface, rebuilt from live capabilities at each step."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Protocol

from personal_agent.application.conversation.answer_results import DirectAnswerResult
from personal_agent.application.conversation.errors import ConversationOperationConflict
from personal_agent.application.conversation.models import (
    ActionObservation,
    DecisionFeedback,
    EffectiveCapabilities,
    EffectiveToolCapability,
    FinalMessage,
    InteractionTrace,
    ModelDecisionRecord,
    ToolCallProposal,
)
from personal_agent.application.conversation.ports import ConversationRevisionStore, InteractionToolPort
from personal_agent.application.conversation.task_context import task_inputs, task_turns
from personal_agent.capabilities.contracts.model import ModelActionDefinition
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.llm_schemas import strictify_schema
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData

from .admission import turn_allows_tool
from .control_tools import ControlToolCall
from .durable_tools import DurableTools
from .requests import build_model_action_definitions, project_test_mode_tools
from .step import ToolStep, ToolStepCall, ToolStepHandlers
from personal_agent.application.conversation.execution_profile import EXECUTION_RESTRICTION_ACTIVE_TEXT


class ProgramHost(Protocol):
    @property
    def tools(self) -> "SessionTools": ...

    @property
    def journal(self) -> ConversationRevisionStore: ...

    def invoke_binding(self, call: ToolStepCall, *, deadline: float,
                       before_write: Callable[[], None]) -> ActionObservation | DecisionFeedback: ...


class ProgramRegistry(Protocol):
    """A synthetic model entry can only narrow a step's already authorized tools."""

    name: str
    key: str

    def project(self, step: ToolStep) -> ToolStep: ...

    def execute(self, call: ToolStepCall, execution: ProgramHost) -> ActionObservation | ControlToolCall | FinalMessage: ...


BatchGuard = Callable[[tuple[ToolCallProposal, ...]], tuple[DecisionFeedback, ...]]
ToolAccess = Callable[[str, dict | None], bool]
CaptureToolAccess = Callable[[InteractionTrace], ToolAccess]


@dataclass(frozen=True, slots=True)
class SessionTools:
    binding: AgentPreset
    journal: ReadonlySessionData
    programs: ProgramRegistry | None
    allows: Callable[[str], bool]
    handlers: ToolStepHandlers
    port: InteractionToolPort
    durable: DurableTools
    capture_access: CaptureToolAccess | None
    inherits_read_only: frozenset[str]
    result_readers: frozenset[str]
    batch_guards: tuple[tuple[frozenset[str], BatchGuard], ...]

    def batch_rejections(self, actions: tuple[ToolCallProposal, ...]) -> dict[str, DecisionFeedback]:
        """Inspect the complete sealed group before separating ordered segments."""
        denied = {}
        for names, check in self.batch_guards:
            group = tuple(action for action in actions if action.tool_name in names)
            if not group:
                continue
            calls = {action.action_id: action.tool_name for action in group}
            for feedback in check(group):
                if (feedback.action_id not in calls or feedback.action_name != calls[feedback.action_id]
                        or feedback.action_id in denied):
                    raise ConversationOperationConflict("批次拒绝必须唯一绑定本组原调用")
                denied[feedback.action_id] = feedback
        return denied

    def require_binding(self, trace: InteractionTrace) -> None:
        if trace.agent_binding != self.binding:
            raise ConversationOperationConflict("原轮次的插件或工具授权与当前配置不同，请使用原配置恢复。")

    def _registered(self, trace: InteractionTrace, platform: str) -> Iterable[EffectiveToolCapability]:
        for item in self.port.list_interaction_tools(principal=trace.principal, source_platform=platform):
            if not self.binding.tools.allows(item.name, item.group) or not self.durable.allows(item.name, trace):
                continue
            tool = EffectiveToolCapability(
                name=item.name, description=item.description,
                input_schema=item.input_schema,
                strict=item.strict, model_integer_string_fields=item.model_integer_string_fields,
                read_only=item.read_only, planning_safe=item.planning_safe, safely_retryable=item.safely_retryable,
                emits_verified_artifact=item.emits_verified_artifact, binding=item.binding,
                concurrency=item.concurrency, tool_loading=item.tool_loading,
            )
            projected = self.handlers.project(tool, trace, platform)
            if projected is not None:
                yield projected

    def effective_capabilities(self, *, run_ref: str, source_platform: str) -> EffectiveCapabilities:
        trace = self.journal.get(run_ref)
        receipts = task_inputs(task_turns(self.journal, run_ref), trace.inputs)
        observations = (item for item in receipts if isinstance(item, ActionObservation))
        return self._capabilities(trace, source_platform, observations)

    def _capabilities(self, trace: InteractionTrace, platform: str,
                      observations: Iterable[ActionObservation]) -> EffectiveCapabilities:
        self.require_binding(trace)
        tools = [tool for group, tool in self.handlers.local_capabilities(trace, platform)
                 if self.allows(tool.name) and self.binding.tools.allows(tool.name, group)]
        tools.extend(self._registered(trace, platform))
        if self.inherits_read_only and "read_only" in trace.execution_restrictions:
            tools = [tool.model_copy(update={"read_only": True}) if tool.name in self.inherits_read_only else tool
                     for tool in tools]
        # This view lives only for this projection. Admission always captures a fresh one.
        access = self.capture_access(trace) if self.capture_access is not None else None
        allowed = (tool for tool in tools if turn_allows_tool(
            trace, tool.name, result_reader=tool.name in self.result_readers, read_only=tool.read_only, planning_safe=tool.planning_safe,
        ) and (access is None or access(tool.name, None)))
        if self.handlers.directory is None:
            return EffectiveCapabilities(tools=tuple(tool for tool in allowed if tool.tool_loading != "on-demand"))
        return self.handlers.directory.project(allowed, observations, self.allows)

    def declarations(self, trace: InteractionTrace, capabilities: EffectiveCapabilities,
                     answer: DirectAnswerResult) -> ToolStep:
        self.require_binding(trace)
        definitions = build_model_action_definitions(
            capabilities, projections=self.handlers.projections, repeatable_tools=self.handlers.repeatable_tools,
            control_actions=tuple(action for action in self.handlers.control_definitions(trace)
                                  if self.allows(action.target_name) and self.binding.tools.allows_name(action.target_name)),
            answer_actions=tuple(action for action in answer.action_definitions()
                                 if self.binding.tools.allows_name(action.target_name)),
        )
        visible = project_test_mode_tools(definitions, enabled=answer.config.test_mode)
        return ToolStep(tuple(item for item in visible if self.handlers.supports(item)), self.handlers)

    def capture(self, trace: InteractionTrace, capabilities: EffectiveCapabilities, answer: DirectAnswerResult,
                *, wrapup: bool) -> ToolStep:
        step = self.declarations(trace, capabilities, answer)
        if wrapup:
            return ToolStep(tuple(a for a in step.definitions if a.kind == "answer_result"), self.handlers)
        if self.programs is not None and self.allows(self.programs.name):
            step = self.programs.project(step)
        # Strict mode is a provider constraint. It must not turn optional SDK
        # parameters into required arguments inside a program.
        return replace(step, definitions=tuple(
            action.model_copy(update={"input_schema": strictify_schema(action.input_schema)})
            if action.strict else action for action in step.definitions
        ))

    def restore(self, definitions: tuple[ModelActionDefinition, ...], record: ModelDecisionRecord) -> ToolStep:
        """Restore exactly what was sent. Live restrictions are enforced again at dispatch."""
        return ToolStep(definitions, self.handlers, frozenset(item.call_id for item in record.dispositions))

    def access_feedback(self, trace: InteractionTrace, action: ToolCallProposal) -> DecisionFeedback | None:
        self.require_binding(trace)
        # Synthetic entries inherit no grants. Their handlers recheck their bound targets.
        if (self.programs is not None and action.handler_key == self.programs.key
                and action.tool_name == self.programs.name and self.allows(action.tool_name)):
            return None
        if (self.handlers.loader is not None and action.handler_key == self.handlers.loader.key
                and self.allows(action.tool_name)):
            return None
        if self.allows(action.tool_name) and self.binding.tools.allows_name(action.tool_name) and (
            self.capture_access is None or self.capture_access(trace)(action.tool_name, action.arguments)
        ):
            return None
        return DecisionFeedback(action_id=action.action_id, reason_code="capability_missing",
            message='This tool or target is outside the current task authorization.', disposition="fail_closed")

    def dispatch_feedback(self, trace: InteractionTrace, action: ToolCallProposal) -> DecisionFeedback | None:
        if not turn_allows_tool(trace, action.tool_name, read_only=action.read_only, planning_safe=action.planning_safe,
                                result_reader=action.tool_name in self.result_readers):
            return DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                reason_code="execution_restricted", message=EXECUTION_RESTRICTION_ACTIVE_TEXT.render(mode=", ".join(sorted(trace.execution_restrictions))))
        return self.access_feedback(trace, action)
