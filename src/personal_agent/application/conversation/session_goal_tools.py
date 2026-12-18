"""Native goal tools bound only to the top-level Conversation driver."""

import json
from functools import partial

from pydantic import ValidationError

from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.tool_result import ToolResultView
from personal_agent.kernel.prompt_registry import PromptCatalog

from .models import ActionObservation, EffectiveToolCapability, InteractionTrace
from .ports import ConversationRevisionStore
from .session_goal import (
    GOAL_UPDATE, CreateGoal, GoalToolCall, MIN_BLOCKED_ROUNDS, ReadGoal, SessionGoalError,
    SessionGoalService, UpdateGoal,
)
from personal_agent.plugins.core.system_prompt.sections import PromptProvider, PromptSection, PromptVariable
from personal_agent.plugins.core.tools.step import ToolStepCall, ToolStepHandler


SESSION_GOAL_HANDLER = "session_goal.v1"
_ARGUMENTS = {"get_goal": ReadGoal, "create_goal": CreateGoal, GOAL_UPDATE: UpdateGoal}
SESSION_GOAL_TOOLS = frozenset(_ARGUMENTS)


class SessionGoalTools:
    def __init__(self, goals: SessionGoalService, journal: ConversationRevisionStore, prompts: PromptCatalog):
        self._goals = goals
        self._journal = journal
        self._prompts = prompts

    @property
    def handler(self) -> ToolStepHandler:
        return ToolStepHandler(SESSION_GOAL_HANDLER, tool_names=SESSION_GOAL_TOOLS,
                               local=True, execute=self.execute, repeatable_in_batch=True)

    def system_guidance(self) -> PromptProvider:
        section = PromptSection(
            self._prompts.get("conversation.goal.tool_guidance"),
            variables=(PromptVariable("blocked_after", str(MIN_BLOCKED_ROUNDS)),),
            when=lambda context: SESSION_GOAL_HANDLER in context.handlers,
        )
        return PromptProvider((section,))

    @property
    def capabilities(self):
        return tuple(partial(self.capability, name) for name in _ARGUMENTS)

    def capability(self, name: str, trace: InteractionTrace, source_platform: str) -> EffectiveToolCapability | None:
        if trace.source_platform != "web" or source_platform != "web":
            return None
        return EffectiveToolCapability(
            name=name, wire_name=name, description=self._prompts.render(f"conversation.goal.{name}"),
            input_schema=_ARGUMENTS[name].model_json_schema(), strict=False,
            read_only=name == "get_goal", planning_safe=name == "get_goal", safely_retryable=True,
            handler_key=SESSION_GOAL_HANDLER,
        )

    def execute(self, call: ToolStepCall) -> ActionObservation:
        action, scope = call.action, call.scope
        try:
            trace = self._journal.get(scope.turn_id)
            if (trace is None or trace.principal != scope.principal or trace.session_id != scope.session_id
                    or trace.source_platform != "web" or call.source_platform != "web" or trace.final_message):
                raise SessionGoalError("GOAL_TOOL_AUTHORITY_REQUIRED")
            trace.require_tool_decision(call.origin, action.action_id)
            request = _ARGUMENTS[action.tool_name].model_validate(action.arguments)
            identity = GoalToolCall(trace.turn_id, action.action_id, call.origin.invocation_id,
                                    canonical_digest({"tool": action.tool_name, "arguments": action.arguments}))
            view = self._goals.model_call(trace.principal, trace.session_id, request,
                                          call=identity, source=trace.goal_round)
            result = view.tool_value()
            status = "succeeded"
        except (SessionGoalError, ValidationError) as exc:
            code = exc.code if isinstance(exc, SessionGoalError) else "GOAL_TOOL_INVALID_UPDATE"
            result = {"error": {"code": code, "message": self._prompts.render(
                f"conversation.goal.error.{code}", blocked_after=MIN_BLOCKED_ROUNDS)}}
            status = "failed"
        return ActionObservation(kind="tool_result", action_id=action.action_id, capability_id=action.tool_name,
                                 status=status, evidence_eligible=False, payload=result,
                                 result_view=ToolResultView(text=json.dumps(result, ensure_ascii=False, separators=(",", ":"))))
