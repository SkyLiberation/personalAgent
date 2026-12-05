"""Admit a result turn against its original task's authority and remaining budget."""

from datetime import UTC, datetime

from personal_agent.application.bash_execution.models import BashJobStatus
from personal_agent.kernel.prompt_registry import PromptCatalog

from .context_materialization import FILE_READ_CAPABILITIES
from .deferred_results import JobResultSource, parent_task
from .journal import InMemoryInteractionJournal
from .models import CommittedUsage, ConversationMessage, InteractionTrace
from .tool_step import ToolPresentation, ToolStepHandler
from .turn_timing import TurnTiming


JOB_RESULT_TOOLS = FILE_READ_CAPABILITIES | {"job_output", "job_list"}


def _present_job_output(_call, result: dict) -> ToolPresentation:
    if result.get("ok") is not True:
        return ToolPresentation(result)
    status = BashJobStatus.model_validate(result["data"])
    public_data = status.model_dump(mode="json", exclude={"notice"})
    return ToolPresentation({**result, "data": public_data}, job_output_notice=status.notice)


BASH_JOB_OUTPUT_HANDLER = ToolStepHandler(
    "job_output.v1", tool_names=frozenset({"job_output"}), present=_present_job_output,
)


class JobResultTurns:
    def __init__(self, journal: InMemoryInteractionJournal, prompts: PromptCatalog, max_wakeups: int):
        self._journal = journal
        self._prompts = prompts
        self._max_wakeups = max_wakeups

    def prepare(
        self, origin: InteractionTrace, tail: InteractionTrace, tail_reply: ConversationMessage,
        *, remaining_model_tokens: int,
    ) -> InteractionTrace | None:
        parent = parent_task(origin)
        notices = self._journal.job_result_candidates(parent)
        limits = self._journal.budget_limits(parent)
        if not notices or limits is None or limits.deadline_at <= datetime.now(UTC):
            return None
        history = self._journal.session_runs(principal=origin.principal, session_id=origin.session_id)
        wakeups = 0
        for turn in reversed(history):
            if turn.messages[-1].role == "user" and turn.usage.model_turns:
                break
            wakeups += turn.job_result is not None
        if wakeups >= self._max_wakeups:
            return None
        related = tuple(turn for turn in history if turn.job_result is not None and turn.job_result.origin == parent)
        consumed = tuple(turn.usage for turn in (origin, *related))
        charge = self._journal.budget_charge(parent)
        tokens = min(remaining_model_tokens,
                     limits.max_total_tokens - charge.tokens - sum(usage.total_tokens for usage in consumed))
        steps = limits.max_steps - charge.steps - sum(usage.model_turns for usage in consumed)
        if tokens <= 0 or steps <= 0:
            return None
        tools = (None if limits.max_tool_calls is None else
                 max(0, limits.max_tool_calls - sum(usage.tool_calls for usage in consumed)))
        source = JobResultSource(origin=parent, delivery_ids=tuple(item.delivery_id for item in notices),
                                works=tuple(dict.fromkeys(item.work for item in notices)),
                                remaining_tokens=tokens, remaining_steps=steps, remaining_tool_calls=tools)
        instruction = self._prompts.render("conversation.job_result", origin_turn_id=origin.turn_id)
        return InteractionTrace(
            turn_id=f"turn_result_{notices[0].delivery_id[:24]}",
            session_id=origin.session_id, principal=origin.principal, source_platform="web",
            messages=(*tail.messages, tail_reply, ConversationMessage(role="system", content=instruction)),
            timing=TurnTiming.start(), job_result=source, inherited_read_only=True,
            answer_protocol_version=origin.answer_protocol_version, answer_result_binding=origin.answer_result_binding,
            tool_profile_binding=origin.tool_profile_binding, skill_scope_digest=origin.skill_scope_digest,
            run_deadline_at=limits.deadline_at,
            usage=CommittedUsage(provider_usage_complete=True, model_calls=0, input_tokens=0, output_tokens=0),
        )

    def source(self, result: InteractionTrace) -> InteractionTrace:
        assert result.job_result is not None
        binding = result.job_result.origin
        origin = self._journal.get(binding.turn_id)
        if origin is None or parent_task(origin) != binding or origin.messages[-1].role != "user":
            raise PermissionError("后台结果轮缺少经核实的原始用户请求")
        return origin
