"""One conversation's tool surface, rebuilt from live capabilities at each step."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Literal

from personal_agent.kernel.contracts.tool import ConversationToolProfile
from personal_agent.kernel.prompt_registry import PromptCatalog

from .answer_results import DirectAnswerResult
from .durable_tools import DurableTools
from .errors import ConversationOperationConflict
from .model_actions import build_model_action_definitions, project_test_mode_tools
from .models import (
    ActionObservation,
    DecisionFeedback,
    EffectiveCapabilities,
    EffectiveToolCapability,
    InteractionTrace,
    ToolCallProposal,
)
from .ports import InteractionToolPort
from .session_goal import GoalRoundPolicy
from .tool_admission import turn_allows_tool
from .tool_step import CurrentToolCapabilities, HistoryResourceCheck, ToolStep, ToolStepHandlers

ToolAccess = Callable[[InteractionTrace, str, dict | None], bool]


@dataclass(frozen=True, slots=True)
class SessionTools:
    binding: ConversationToolProfile
    handlers: ToolStepHandlers
    port: InteractionToolPort
    durable: DurableTools
    prompts: PromptCatalog
    access: ToolAccess | None
    inherits_read_only: frozenset[str]
    result_readers: frozenset[str]

    def require_binding(self, trace: InteractionTrace) -> None:
        if trace.tool_profile_binding != self.binding:
            raise ConversationOperationConflict("原轮次的工具授权与当前配置不同，请使用原配置恢复。")

    def _registered(self, trace: InteractionTrace, platform: str) -> Iterable[EffectiveToolCapability]:
        for item in self.port.list_interaction_tools(principal=trace.principal, source_platform=platform):
            if not self.binding.allows(item.name, item.group) or not self.durable.allows(item.name, trace):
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

    def capabilities(self, trace: InteractionTrace, platform: str,
                     observations: Iterable[ActionObservation]) -> EffectiveCapabilities:
        self.require_binding(trace)
        tools = [tool for group, tool in self.handlers.local_capabilities(trace, platform)
                 if self.binding.allows(tool.name, group)]
        tools.extend(self._registered(trace, platform))
        if self.inherits_read_only and "read_only" in trace.execution_restrictions:
            tools = [tool.model_copy(update={"read_only": True}) if tool.name in self.inherits_read_only else tool
                     for tool in tools]
        allowed = (tool for tool in tools if turn_allows_tool(
            trace, tool.name, result_reader=tool.name in self.result_readers, read_only=tool.read_only, planning_safe=tool.planning_safe,
        ) and (self.access is None or self.access(trace, tool.name, None)))
        exposed, directories = self.handlers.project_loaders(allowed, observations)
        return EffectiveCapabilities(tools=exposed, mcp_directories=directories)

    def capture(self, trace: InteractionTrace, capabilities: EffectiveCapabilities, answer: DirectAnswerResult,
                *, wrapup: bool, guidance_enabled: bool) -> ToolStep:
        self.require_binding(trace)
        definitions = build_model_action_definitions(
            capabilities, experiment_run=trace.deployment_digest is not None,
            repeatable_tools=self.handlers.repeatable_tools,
            control_actions=tuple(action for action in self.handlers.control_definitions(trace)
                                  if self.binding.allows_name(action.target_name)),
            answer_actions=tuple(action for action in answer.action_definitions()
                                 if self.binding.allows_name(action.target_name)),
            prompts=self.prompts,
        )
        if wrapup:
            definitions = tuple(action for action in definitions if action.kind == "answer_result")
        return self.handlers.capture(
            project_test_mode_tools(definitions, enabled=answer.config.test_mode), capabilities,
            prompts=self.prompts, guidance_enabled=guidance_enabled,
        )

    def access_feedback(self, trace: InteractionTrace, action: ToolCallProposal) -> DecisionFeedback | None:
        self.require_binding(trace)
        # The loader is synthetic. Its handler reprojects the directory and checks each requested binding.
        if action.handler_key == self.handlers.loader.key:
            return None
        if self.binding.allows_name(action.tool_name) and (
            self.access is None or self.access(trace, action.tool_name, action.arguments)
        ):
            return None
        return DecisionFeedback(action_id=action.action_id, reason_code="capability_missing",
            message=self.prompts.get("conversation.tool.out_of_scope").template, disposition="fail_closed")

    def dispatch_feedback(self, trace: InteractionTrace, action: ToolCallProposal,
                          gate: Literal["active", "wrapup", "superseded"]) -> DecisionFeedback | None:
        # A terminal goal update may have committed before its tool receipt. Its owner validates exact replay.
        if not GoalRoundPolicy.allows_dispatch(trace, action.tool_name, gate):
            return DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                reason_code="goal_round_inactive", message=self.prompts.get("conversation.goal.round_superseded").template)
        if not turn_allows_tool(trace, action.tool_name, read_only=action.read_only, planning_safe=action.planning_safe,
                                result_reader=action.tool_name in self.result_readers):
            return DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
                reason_code="execution_restricted", message=self.prompts.render(
                    "conversation.execution_restriction.active", mode=", ".join(sorted(trace.execution_restrictions))))
        return self.access_feedback(trace, action)


SessionToolsFactory = Callable[
    [CurrentToolCapabilities, HistoryResourceCheck | None, Callable[[InteractionTrace], bool]], SessionTools
]
