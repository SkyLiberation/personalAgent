"""Native goal tools bound only to the top-level Conversation driver."""

import json
from functools import partial

from pydantic import ValidationError

from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.tool_result import ToolResultView

from .models import ActionObservation, EffectiveToolCapability, InteractionTrace
from .ports import ConversationRevisionStore
from .session_goal import (
    GOAL_UPDATE, CreateGoal, GoalToolCall, MIN_BLOCKED_ROUNDS, ReadGoal, SessionGoalError,
    SessionGoalService, UpdateGoal,
)
from personal_agent.plugins.core.system_prompt.sections import PromptProvider, PromptSection, PromptVariable
from personal_agent.plugins.core.tools.step import ToolStepCall, ToolStepHandler
from personal_agent.kernel.contracts.prompt import PromptSpec

GOAL_TOOL_GUIDANCE = PromptSpec('conversation.goal.tool_guidance', 'v4-en.1', """## Long-running session goals
Use create_goal when the direct human request calls for work to continue after this turn. Infer the objective even when the user does not use the word goal. Respect the user's turn boundaries. When asked to reply first and work later, save the objective, leave it active, and deliver that reply now. The host starts the next turn after this response is committed. Perform the deferred work then. When an accepted background job's result is all the user needs, use its existing delivery. If there is a separate objective that requires continuation, create a goal and use the original job's result in the next round. Handle single-turn tasks directly. Preserve the goal while answering incidental questions. Edit or pause it only on a direct human request. If the user asks to continue an active but disarmed goal, use update_goal with resume. The user can resume an explicitly paused goal with /goal resume. Use the exact ID and revision from get_goal. Mark complete when the entire objective is achieved. Report the concrete blocked_reason only after the same condition persists for at least {blocked_after} automatic rounds and an external change is needed. Continue while useful work remains.""")

GOAL_DESCRIPTIONS = {
    'get_goal': 'Read the current session goal, including the exact ID and revision for updates.',
    'create_goal': (
        'Save the concrete objective of a direct human request that requires automatic continuation '
        'across turns. When the user assigns work to a later turn, create the goal and deliver the '
        'requested current-turn reply. Perform the deferred work in the automatic turn. For an '
        'accepted background job that only needs a result report, rely on its job handle and '
        'delivery flow. Optional max_goal_rounds defaults to 256.'
    ),
    'update_goal': (
        'Update the exact goal_id and revision. Use edit to replace objective or max_goal_rounds, '
        'pause to pause and resume to rearm. Use complete upon achievement or blocked with a '
        'concrete blocked_reason.'
    ),
}

GOAL_ERRORS = {
    'GOAL_INVALID_EDIT': 'An edit requires a replacement objective or round limit.',
    'GOAL_INVALID_MAX_ROUNDS': 'The round limit must be a positive integer at least as large as the number of admitted rounds.',
    'GOAL_NOT_FOUND': 'There is no current session goal.',
    'GOAL_STALE_REVISION': 'The goal ID or revision is stale. Read the current state with get_goal.',
    'GOAL_ALREADY_EXISTS': "An unfinished session goal already exists. Read its state and follow the user's request.",
    'GOAL_INVALID_TRANSITION': 'The current phase, activation or round budget precludes this operation. Read the state with get_goal.',
    'GOAL_TOOL_INVALID_UPDATE': (
        'Check the goal arguments. Limits and revisions must be positive integers. An edit needs a '
        'replacement field and a blocked update needs a concrete reason.'
    ),
    'GOAL_TOOL_AUTHORITY_REQUIRED': (
        'This action requires a direct top-level human request, or a terminal report from this exact '
        'goal round.'
    ),
    'GOAL_TOOL_BLOCK_THRESHOLD': (
        'Reporting an autonomous blocker requires the same condition to persist for at least '
        '{blocked_after} goal rounds.'
    ),
    'GOAL_TOOL_RESUME_PAUSED': 'This goal is paused. The user can resume it with /goal resume.',
    'GOAL_TOOL_CALL_CONFLICT': 'This call ID already belongs to another request.',
}


SESSION_GOAL_HANDLER = "session_goal.v1"
_ARGUMENTS = {"get_goal": ReadGoal, "create_goal": CreateGoal, GOAL_UPDATE: UpdateGoal}
SESSION_GOAL_TOOLS = frozenset(_ARGUMENTS)


class SessionGoalTools:
    def __init__(self, goals: SessionGoalService, journal: ConversationRevisionStore):
        self._goals = goals
        self._journal = journal

    @property
    def handler(self) -> ToolStepHandler:
        return ToolStepHandler(SESSION_GOAL_HANDLER, tool_names=SESSION_GOAL_TOOLS,
                               local=True, execute=self.execute, repeatable_in_batch=True)

    def system_guidance(self) -> PromptProvider:
        section = PromptSection(
            GOAL_TOOL_GUIDANCE,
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
            name=name, wire_name=name, description=GOAL_DESCRIPTIONS[name],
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
            result = {"error": {"code": code, "message": GOAL_ERRORS[code].format(blocked_after=MIN_BLOCKED_ROUNDS)}}
            status = "failed"
        return ActionObservation(kind="tool_result", action_id=action.action_id, capability_id=action.tool_name,
                                 status=status, evidence_eligible=False, payload=result,
                                 result_view=ToolResultView(text=json.dumps(result, ensure_ascii=False, separators=(",", ":"))))
