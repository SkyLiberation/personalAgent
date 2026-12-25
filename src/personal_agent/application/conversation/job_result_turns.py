"""Admit a result turn against its original task's authority and remaining budget."""


from personal_agent.plugins.core.session_data.deferred_journal import DeferredConversationJournal
from .deferred_results import JobResultSource, parent_task
from .models import CommittedUsage, ConversationMessage, InteractionTrace
from .resource_policy import ResourcePolicy
from .turn_timing import TurnTiming
from personal_agent.kernel.contracts.prompt import PromptSpec

JOB_RESULT_TEXT = PromptSpec('conversation.job_result', '2026-12-03.en.v1', (
    'Report the background result of original task {origin_turn_id}. Use the original user '
    'request and the receipt and output received in this turn. Report the outcome and evidence. '
    'Distinguish success, failure, cancellation, and an unknown outcome. Only read-only lookups '
    'for the original work are available.'
))


class JobResultTurns:
    def __init__(self, journal: DeferredConversationJournal, resources: ResourcePolicy):
        self._journal = journal
        self._resources = resources

    def prepare(
        self, origin: InteractionTrace, history: tuple[ConversationMessage, ...],
    ) -> InteractionTrace | None:
        parent = parent_task(origin)
        notices = self._journal.job_result_candidates(parent)
        if not notices or (allowance := self._resources.result_allowance(origin)) is None:
            return None
        source = JobResultSource(origin=parent, delivery_ids=tuple(item.delivery_id for item in notices),
                                works=tuple(dict.fromkeys(item.work for item in notices)),
                                remaining_tokens=allowance.tokens, remaining_steps=allowance.steps,
                                remaining_tool_calls=allowance.tools)
        instruction = JOB_RESULT_TEXT.render(origin_turn_id=origin.turn_id)
        return InteractionTrace(
            turn_id=f"turn_result_{notices[0].delivery_id[:24]}",
            session_id=origin.session_id, principal=origin.principal, source_platform="web",
            messages=(*history, ConversationMessage(role="system", content=instruction)),
            timing=TurnTiming.start(), job_result=source, inherited_read_only=True,
            answer_protocol_version=origin.answer_protocol_version, answer_result_binding=origin.answer_result_binding,
            agent_binding=origin.agent_binding, skill_scope_digest=origin.skill_scope_digest,
            run_deadline_at=allowance.deadline,
            usage=CommittedUsage(provider_usage_complete=True, model_calls=0, input_tokens=0, output_tokens=0),
        )

    def source(self, result: InteractionTrace) -> InteractionTrace:
        assert result.job_result is not None
        binding = result.job_result.origin
        origin = self._journal.get(binding.turn_id)
        if origin is None or parent_task(origin) != binding or origin.messages[-1].role != "user":
            raise PermissionError("后台结果轮缺少经核实的原始用户请求")
        return origin
