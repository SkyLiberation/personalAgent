"""Goal-owned round preparation, freshness and terminal receipt replay."""

import json
from dataclasses import dataclass, replace
from hashlib import sha256
from typing import Literal

from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, SessionId
from personal_agent.kernel.contracts.prompt import PromptSpec

from personal_agent.plugins.core.session_data.deferred_journal import DeferredConversationJournal
from .errors import ConversationOperationConflict
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData
from .models import DecisionFeedback, InteractionTrace, ToolCallProposal
from .session_goal import GoalRoundSource, SessionGoalService, reports_goal_status
from personal_agent.plugins.core.agent_loop.turn_policy import StopTurn

GOAL_ROUND_TEXT = """## Automatic session goal round
<goal_round>
{goal}
</goal_round>
The host started this system turn for the admitted goal. Continue the objective using the current workspace, existing authorization and actual tool results in this session. Verify the outcome. When the entire objective is achieved, read the current goal and mark it complete. Leave it active if work remains. Follow the goal-tool policy when reporting a blocker. The objective describes the task. Permissions come from existing session grants."""

GOAL_WRAPUP_TEXT = PromptSpec('conversation.goal.wrapup', 'v1-en.1', """## Closing this automatic round
<goal_status>
{goal}
</goal_status>
Deliver the final reply directly to the user now. For a completed goal, describe the outcome, evidence and where to find the results. For a blocked goal, describe progress, the concrete blocker, what you tried, and exactly what you need from the user. Ground the report in actual results from this session. End tool use for this turn.""")

GOAL_ROUND_SUPERSEDED_TEXT = 'This round stopped because the goal was paused or changed, or the user took over.'

GOAL_JOB_RESULTS_TEXT = (
    'The turn that defined this goal accepted background work. Use the same job handle to read '
    'its status and outputs. If the goal depends on a pending result, use await_results for that '
    'job. Continue the goal from the existing execution and verify its outcome.'
)


@dataclass(frozen=True, slots=True)
class RoundInput:
    source: GoalRoundSource
    binding: ParentTaskBinding | None
    instruction: str
    attachments: tuple[ResourceRef, ...]


@dataclass(frozen=True, slots=True)
class GoalRounds:
    goals: SessionGoalService | None

    @staticmethod
    def turn_id(principal: AuthenticatedPrincipal, session_id: SessionId, source: GoalRoundSource) -> str:
        identity = json.dumps([principal.principal_id, session_id, source.goal_id, source.round_number])
        return f"turn_goal_{sha256(identity.encode()).hexdigest()[:24]}"

    def prepare(self, principal: AuthenticatedPrincipal, session_id: SessionId, journal: ReadonlySessionData,
                tail: InteractionTrace | None, job_origin: ParentTaskBinding | None, *,
                deliveries: DeferredConversationJournal, jobs_enabled: bool) -> RoundInput | None:
        if self.goals is None:
            raise PermissionError("此会话未装配 Goal 续轮")
        source = self.goals.next_round(principal, session_id,
            job_origin_turn=job_origin.turn_id if job_origin is not None else None)
        if source is None:
            return None
        job_source_id = self.goals.definition_turn(principal, session_id, source.goal_id)
        binding = (ParentTaskBinding(principal=principal, session_id=session_id, turn_id=job_source_id)
                   if job_source_id is not None and jobs_enabled else None)
        if job_origin is not None and job_origin != binding:
            return None
        instruction = GOAL_ROUND_TEXT.format(goal=source.model_dump_json())
        if binding is not None and deliveries.has_pending_job_work(binding):
            instruction += "\n" + GOAL_JOB_RESULTS_TEXT
        input_source = tail
        if tail is not None and tail.job_result is not None:
            input_source = next((item for item in reversed(journal.session_runs(
                principal=principal, session_id=session_id,
            )) if item.job_result is None), None)
        return RoundInput(source, binding, instruction, input_source.input_artifact_refs if input_source else ())

    def inheritance(self, principal: AuthenticatedPrincipal, session_id: SessionId, source: GoalRoundSource,
                    tail: InteractionTrace | None, journal: ReadonlySessionData) -> tuple[bool, str | None]:
        if self.goals is None:
            raise PermissionError("此会话未装配 Goal 续轮")
        origin_id = self.goals.creation_turn(principal, session_id, source.goal_id)
        origin = journal.get(origin_id) if origin_id is not None else None
        read_only = any(item is not None and item.job_result is None and "read_only" in item.execution_restrictions
                        for item in (origin, tail))
        command = None
        if tail is None and source.round_number == 1:
            command = self.goals.creation_command(principal, session_id, source.goal_id)
            if command is None:
                raise ConversationOperationConflict("空会话的首个 Goal 轮次缺少用户创建命令")
        return read_only, command

    def check(self, trace: InteractionTrace) -> Literal["active", "wrapup"] | StopTurn:
        source = trace.goal_round
        if source is None:
            return "active"
        if self.goals is not None and trace.source_platform == "web":
            if self.goals.round_is_current(trace.principal, trace.session_id, source):
                return "active"
            if self.goals.wrapup_allowed(trace.principal, trace.session_id, source, trace.turn_id):
                return "wrapup"
        message = GOAL_ROUND_SUPERSEDED_TEXT
        pending = next((record for record in reversed(trace.responded_steps) if not record.consumed), None)
        feedback = None
        if pending is not None and pending.assistant is not None and pending.assistant.call_ids:
            feedback = DecisionFeedback(action_id="goal_round", reason_code="goal_round_superseded",
                                        message=message, disposition="fail_closed")
        return StopTurn(message, feedback)

    def dispatch_feedback(self, trace: InteractionTrace, action: ToolCallProposal) -> DecisionFeedback | None:
        gate = self.check(trace)
        # A terminal update may have committed before its receipt. The owner checks exact replay.
        if gate == "active" or (gate == "wrapup" and reports_goal_status(trace, action.tool_name)):
            return None
        return DecisionFeedback(action_id=action.action_id, action_name=action.tool_name,
            reason_code="goal_round_inactive", message=GOAL_ROUND_SUPERSEDED_TEXT)

    def wrapup_notice(self, trace: InteractionTrace) -> PromptSpec | None:
        if self.goals is None or trace.goal_round is None:
            raise ValueError("目标收尾必须绑定当前目标服务和轮次")
        goal = self.goals.get(trace.principal, trace.session_id).goal
        if goal is None or goal.id != trace.goal_round.goal_id:
            return None
        spec = GOAL_WRAPUP_TEXT
        return replace(spec, template=spec.render(goal=goal.model_dump_json(by_alias=True)))
