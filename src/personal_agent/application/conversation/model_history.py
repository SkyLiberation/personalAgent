"""Native model exchanges projected from the run's canonical decision facts."""
from bisect import bisect_left
from collections.abc import Callable, Sequence
from dataclasses import dataclass
import json
from typing import Any

from personal_agent.capabilities.contracts.model import (
    ModelActionDefinition, ModelAssistantMessage, ModelHistoryEntry, ModelRejectedOutput, ModelResponseRecord,
    ModelToolExchange, ModelToolResult, ModelUserHistoryMessage, StructuredModelResponse,
)
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import ExecutionScope

from .artifact_sources import tool_result_artifact_refs
from .interaction_projection import ProjectedInteractionInput, render_interaction_input, render_decision_feedback
from .analysis_tasks import task_message_indices
from .errors import ConversationOperationConflict
from .history_fold import HistoryFold, fold_history, history_digest_text, step_nodes
from .history_models import (
    HistoryBlockBinding, HistoryBlockRole, HistoryCompactionCheckpoint, HistoryItemKey, HistoryNode, HistoryPrune,
)
from .history_tool_pruning import prune_history_tool_result
from .todo import TodoSnapshot, TodoVersionRef
from .todo_tools import render_todo_receipt
from .models import (
    ActionObservation, ArtifactSourceInput, DecisionFeedback, InteractionTrace, ModelCallDisposition,
    ModelDecisionRecord, SubmittedFinal, ToolCallInterval,
)


LoopFeedbackProvider = Callable[[ExecutionScope, ModelToolExchange], tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class LoopHistoryInput:
    trace: InteractionTrace
    previous_turns: tuple[InteractionTrace, ...]
    messages: list[dict[str, Any]]
    observations: tuple[ProjectedInteractionInput, ...]
    actions: tuple[ModelActionDefinition, ...]
    todo: TodoSnapshot | None
    prompts: PromptCatalog
    message_sources: tuple[HistoryNode | None, ...] = ()


@dataclass(frozen=True, slots=True)
class HistoryPromptAddition:
    version: str
    content: str
    source: HistoryNode


@dataclass(frozen=True, slots=True)
class LoopHistoryView:
    messages: list[dict[str, Any]]
    exchanges: tuple[ModelHistoryEntry, ...]
    unpaired: tuple[ProjectedInteractionInput, ...]
    todo_visible: bool
    prompt_additions: tuple[HistoryPromptAddition, ...]
    blocks: tuple[HistoryBlockBinding, ...]
    candidate_prunes: tuple[HistoryPrune, ...]
    activation_digest: str
    plan_review_visible: bool = False


LoopHistoryReader = Callable[[LoopHistoryInput], LoopHistoryView]


def read_loop_history(
    context: LoopHistoryInput, *, surface: HistoryFold | None = None,
    prune_eligible: frozenset[tuple[str, int]] = frozenset(),
    prompt_additions: tuple[HistoryPromptAddition, ...] = (),
) -> LoopHistoryView:
    trace, previous = context.trace, context.previous_turns
    if surface is None:
        surface = fold_history((*previous, trace))
    rendering = _HistoryRendering(surface, prune_eligible, trace.revision + 1, [], [])
    exchanges, unpaired, todo_visible = project_conversation_history(
        trace, previous, context.observations, prompts=context.prompts,
        todo=context.todo, rendering=rendering,
    )
    messages, exchanges, omitted = omit_replayed_delivered_answers(trace, previous, context.messages, exchanges)
    blocks = [HistoryBlockBinding(section="messages", index=index - bisect_left(omitted, index), sources=(source,),
                                  role="summary_body" if source.kind == "summary" else "source")
              for index, source in enumerate(context.message_sources) if source is not None and index not in omitted]
    blocks.extend(rendering.blocks)
    latest_review = trace.plan_mode.reviews[-1] if trace.plan_mode is not None and trace.plan_mode.reviews else None
    review_node = (HistoryNode(turn_id=trace.turn_id, kind="result", step_no=latest_review.step_no,
                               call_id=latest_review.call_id) if latest_review is not None else None)
    return LoopHistoryView(messages, exchanges, unpaired, todo_visible, prompt_additions, tuple(blocks),
                           tuple(rendering.prunes), surface.digest,
                           plan_review_visible=review_node is not None
                           and any(review_node in block.sources for block in rendering.blocks))


@dataclass(slots=True)
class _HistoryRendering:
    surface: HistoryFold
    prune_eligible: frozenset[tuple[str, int]]
    revision: int
    blocks: list[HistoryBlockBinding]
    prunes: list[HistoryPrune]

    def bind(self, index: int, node: HistoryNode, part: str | None = None, *, role: HistoryBlockRole = "source") -> None:
        self.blocks.append(HistoryBlockBinding(section="model_history", index=index, part=part, sources=(node,), role=role))

    def result(self, node: HistoryNode, text: str, prompts: PromptCatalog, *, eligible: bool) -> tuple[str, HistoryNode]:
        if node in self.surface.pruned:
            activated = self.surface.pruned[node]
            return activated.shortened_text, activated.replacement
        if not eligible or (node.turn_id, node.step_no) not in self.prune_eligible:
            return text, node
        shortened = prune_history_tool_result(text, prompts=prompts)
        if len(shortened) >= len(text):
            return text, node
        replacement = node.model_copy(update={"created_revision": self.revision})
        self.prunes.append(HistoryPrune(target=node, replacement=replacement,
            source_digest=history_digest_text(text), shortened_digest=history_digest_text(shortened), shortened_text=shortened))
        return shortened, replacement


def recorded_history_artifact_refs(sources: Sequence[InteractionTrace]) -> frozenset[ResourceRef]:
    """Identify derived history artifacts without granting model visibility."""
    return frozenset(ref for source in sources if source.history_compaction is not None
        for ref in (*source.history_compaction.prior_snapshot_refs, source.history_compaction.snapshot_ref))


def add_loop_feedback(
    history: tuple[ModelHistoryEntry, ...], scope: ExecutionScope, providers: tuple[LoopFeedbackProvider, ...],
) -> tuple[ModelHistoryEntry, ...]:
    projected: list[ModelHistoryEntry] = []
    for exchange in history:
        if isinstance(exchange, ModelToolExchange) and exchange.results:
            extra = tuple(line for provider in providers for line in provider(scope, exchange))
            if extra:
                exchange = exchange.model_copy(update={"runtime_feedback": (*exchange.runtime_feedback, *extra)})
        projected.append(exchange)
    return tuple(projected)


def input_identity(item) -> HistoryItemKey | None:
    if isinstance(item, (ActionObservation, DecisionFeedback)):
        return HistoryItemKey(kind=item.kind, action_id=item.action_id,
                              decision_turn=getattr(item, "decision_turn", None))
    return None


def latest_unpaired_rejected_output(
    trace: InteractionTrace,
    visible_feedback: Sequence[ProjectedInteractionInput],
    read_response_records: Callable[[str, ModelDecisionRecord], tuple[ModelResponseRecord, ...]],
) -> tuple[HistoryNode, ModelRejectedOutput] | None:
    """Only a visible Runtime rejection may refer to an unpaired provider response."""
    record = next(reversed(trace.responded_steps), None)
    if record is None or record.assistant is not None or record.blocked_by is None or not record.consumed:
        return None
    for item in visible_feedback:
        source = item.source
        if (source is not None and source.turn_id == trace.turn_id and isinstance(item.observation, DecisionFeedback)
                and input_identity(item.observation) == record.blocked_by):
            return source, read_response_records(trace.turn_id, record)[-1].rejected_output()
    return None


def decision_input_indices(trace: InteractionTrace, record: ModelDecisionRecord) -> tuple[int, ...]:
    if record.step_no is None or record.assistant is None:
        return ()
    ids = set(record.assistant.call_ids)
    indices = []
    for index, item in enumerate(trace.inputs):
        if record.blocked_by is not None and input_identity(item) == record.blocked_by:
            indices.append(index)
        elif isinstance(item, DecisionFeedback):
            if item.decision_turn == record.step_no:
                indices.append(index)
        elif isinstance(item, ActionObservation) and item.action_id in ids:
            # A rejected ID may be reused in a later corrected proposal. A
            # completed ID may also be proposed again and explicitly rejected.
            # Late recovered execution facts still belong to the latest caller
            # that was not rejected, even if their append follows another turn.
            eligible = []
            for caller in trace.model_decisions:
                if caller.assistant is None or caller.input_start > index or item.action_id not in caller.assistant.call_ids:
                    continue
                rejected = any(isinstance(feedback, DecisionFeedback)
                    and feedback.decision_turn == caller.step_no
                    and feedback.tool_rejection is not None
                    and feedback.tool_rejection.phase == "before_dispatch"
                    and item.action_id in feedback.tool_rejection.call_ids
                    for feedback in trace.inputs)
                if not rejected:
                    eligible.append(caller.step_no)
            if eligible and eligible[-1] == record.step_no:
                indices.append(index)
    return tuple(indices)


def update_decisions(
    trace: InteractionTrace | None, *, inputs, step_no: int,
    response: StructuredModelResponse | None = None,
    dispositions: tuple[ModelCallDisposition, ...] = (),
    tool_intervals: tuple[ToolCallInterval, ...] = (),
) -> tuple[ModelDecisionRecord, ...]:
    records = list(trace.model_decisions if trace is not None else ())
    index = next((i for i in range(len(records) - 1, -1, -1)
                  if records[i].step_no == step_no), None)
    if index is None:
        if dispositions or tool_intervals:
            raise ConversationOperationConflict("控制处置缺少同轮原生模型响应")
        return tuple(records)
    record = records[index]
    current = {item.call_id: item for item in record.dispositions}
    for item in dispositions:
        if record.assistant is None or item.call_id not in record.assistant.call_ids:
            raise ConversationOperationConflict("控制处置未绑定原调用")
        if item.call_id in current and current[item.call_id] != item:
            raise ConversationOperationConflict("已提交控制处置不能改写")
        current[item.call_id] = item
    blocked_by = record.blocked_by
    if blocked_by is None:
        feedback = next((item for item in inputs if isinstance(item, DecisionFeedback)
                         and item.decision_turn == step_no), None)
        blocked_by = input_identity(feedback) if feedback is not None else None
    records[index] = record.with_tool_intervals(tool_intervals).model_copy(update={
        "dispositions": tuple(current.values()), "blocked_by": blocked_by,
    })
    return tuple(records)


def validate_decision_extension(previous: InteractionTrace, current: InteractionTrace) -> None:
    if len(current.model_decisions) < len(previous.model_decisions):
        raise ConversationOperationConflict("原生模型历史不可删除")
    for old, new in zip(previous.model_decisions, current.model_decisions):
        if old == new:
            continue
        if len(new.attempts) < len(old.attempts) or (old.consumed and len(new.attempts) != len(old.attempts)):
            raise ConversationOperationConflict("模型尝试不可删除，已消费调用不可增加尝试")
        for prior, observed in zip(old.attempts, new.attempts):
            if prior == observed:
                continue
            try:
                if prior.observe(observed) != observed:
                    raise ValueError("observed attempt lost a settled fact")
            except ValueError as error:
                raise ConversationOperationConflict("已结算的模型尝试不可改写") from error
        intervals = {item.call_id: item for item in new.tool_intervals}
        if any(item.call_id not in intervals or not intervals[item.call_id].extends(item) for item in old.tool_intervals):
            raise ConversationOperationConflict("已记录的工具计时不可删除或改写")
        if (old.invocation_id != new.invocation_id or old.operation != new.operation or old.request != new.request
                or old.history != new.history or old.prepared_composition != new.prepared_composition
                or old.step_no != new.step_no or old.input_start != new.input_start
                or old.replaces_invocation_id != new.replaces_invocation_id
                or (old.replaced_by_invocation_id is not None and old.replaced_by_invocation_id != new.replaced_by_invocation_id)
                or (old.terminal_provider_failure is not None and old.terminal_provider_failure != new.terminal_provider_failure)
                or (old.retry_stop_reason is not None and old.retry_stop_reason != new.retry_stop_reason)
                or old.step_started_at != new.step_started_at
                or (old.assistant_assembled_at is not None and old.assistant_assembled_at != new.assistant_assembled_at)
                or (old.consumed and old.step_closed_at != new.step_closed_at)
                or new.response_refs[:len(old.response_refs)] != old.response_refs
                or new.protocol_exchanges[:len(old.protocol_exchanges)] != old.protocol_exchanges
                or new.dispositions[:len(old.dispositions)] != old.dispositions
                or (old.blocked_by is not None and old.blocked_by != new.blocked_by)
                or (old.consumed and (not new.consumed or old.active_response_refs != new.active_response_refs
                    or old.assistant != new.assistant or old.status != new.status
                    or old.protocol_exchanges != new.protocol_exchanges or old.diagnostics != new.diagnostics))):
            raise ConversationOperationConflict("模型调用、响应及已提交处置不可改写")


def control_todo_snapshots(traces: Sequence[InteractionTrace], current: TodoSnapshot | None = None
                           ) -> dict[TodoVersionRef, TodoSnapshot]:
    values = {snapshot.ref: snapshot for trace in traces for snapshot in trace.todo_revisions}
    if current is not None:
        values[current.ref] = current
    return values


def render_control_disposition(disposition: ModelCallDisposition, *, prompts: PromptCatalog,
                               trace: InteractionTrace | None = None, todo: TodoSnapshot | None = None) -> str:
    if disposition.restriction is not None:
        return prompts.render("conversation.execution_restriction.active", mode=disposition.restriction)
    if disposition.todo_ref is not None:
        if todo is None and trace is not None:
            todo = next((snapshot for snapshot in trace.todo_revisions if snapshot.ref == disposition.todo_ref), None)
        encoded = (render_todo_receipt(todo, prompts=prompts) if todo is not None
                   else disposition.todo_ref.model_dump_json())
        return prompts.render("conversation.todo.accepted", checklist=encoded)
    message = prompts.get("conversation.native_control." + disposition.status).template
    if disposition.operation == "request_clarification" and trace is not None:
        question = next(item for item in trace.questions if item.call_id == disposition.call_id)
        return json.dumps({"request_id": question.request_id, "status": question.closed_reason or "requested"},
                          ensure_ascii=False)
    mode = trace.plan_mode if trace is not None and disposition.operation == "exit_plan_mode" else None
    if mode is not None:
        submitted = next((review for review in mode.reviews if review.call_id == disposition.call_id), None)
        if submitted is not None:
            vote = next((vote for vote in mode.decisions if (vote.plan_id, vote.revision, vote.call_id)
                         == (submitted.plan_id, submitted.revision, submitted.call_id)), None)
            body = {"plan": submitted.model_dump(mode="json"), "decision": vote.model_dump(mode="json") if vote else None}
            return f"{message}\n{json.dumps(body, ensure_ascii=False)}"
    return message


def _submitted_arguments(assistant: ModelAssistantMessage, call_id: str, action_name: str) -> dict | None:
    for call in assistant.payload.get("tool_calls") or ():
        if call["id"] != call_id:
            continue
        function = call.get("function")
        if not isinstance(function, dict) or function.get("name") != action_name:
            return None
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            try:
                value = json.loads(arguments)
            except ValueError:
                return None
            return value if isinstance(value, dict) else None
    return None


def _paired_rejection_content(
    rejection: DecisionFeedback, assistant: ModelAssistantMessage, call_id: str, prompts: PromptCatalog,
) -> str:
    unpaired = tuple(call for call in rejection.rejected_action_invocations if call.call_id not in assistant.call_ids)
    repair = rejection.required_repair
    if rejection.rejected_action_invocations and not unpaired and rejection.action_diagnostics and all(
        diagnostic.error_type == "schema_type" and f"`{diagnostic.field_path}`" in repair
        for diagnostic in rejection.action_diagnostics
    ):
        return f"{rejection.message}\n{repair}" if rejection.action_id == call_id else repair
    return render_decision_feedback(rejection.model_copy(update={"rejected_action_invocations": unpaired}),
        prompts=prompts, submitted_arguments=_submitted_arguments(assistant, call_id, rejection.action_name))


def _successful_skill_name(item: ProjectedInteractionInput | None) -> str | None:
    observation = item.observation if item is not None else None
    skill = observation.loaded_skill if isinstance(observation, ActionObservation) else None
    return skill.name if skill is not None else None


def project_model_history(
    trace: InteractionTrace, visible: Sequence[ProjectedInteractionInput],
    *, prompts: PromptCatalog, rendering: _HistoryRendering, offset: int,
    todo: TodoSnapshot | None = None, todo_snapshots: dict[TodoVersionRef, TodoSnapshot],
) -> tuple[tuple[ModelHistoryEntry, ...], tuple[ProjectedInteractionInput, ...], bool]:
    """Use only already materialized/visible facts, never raw tool payloads."""
    keyed = {item.source.ordinal: item for item in visible
             if item.source is not None and item.source.turn_id == trace.turn_id}
    artifacts = {item.observation.resource.resource_ref: item for item in visible
                 if isinstance(item.observation, ArtifactSourceInput)}
    published = tool_result_artifact_refs(trace)
    consumed: set[int] = set()
    exchanges: list[ModelHistoryEntry] = []
    if trace.direct_goal_command is not None:
        rendering.bind(offset, HistoryNode(turn_id=trace.turn_id, kind="goal_command"))
        exchanges.append(ModelUserHistoryMessage(user_text=trace.direct_goal_command))
    emitted_turns: set[int] = set()
    current_todo_visible = False
    steering = iter(trace.steering)
    supplement = next(steering, None)
    last_skill_name: str | None = None
    consecutive_skill_loads = 0
    for record in trace.model_decisions:
        if record.step_no is None:
            continue
        while supplement is not None and supplement.after_step < record.step_no:
            rendering.bind(offset + len(exchanges), HistoryNode(turn_id=trace.turn_id, kind="steer",
                step_no=supplement.after_step, call_id=supplement.client_request_id))
            exchanges.append(ModelUserHistoryMessage(user_text=supplement.text))
            supplement = next(steering, None)
            last_skill_name = None
            consecutive_skill_loads = 0
        if not record.consumed:
            continue
        if record.assistant is None:
            # A failed envelope has no legal call IDs; do not invent a native exchange.
            continue
        assistant_node, *result_nodes = step_nodes(trace.turn_id, record.step_no, record.assistant.call_ids)
        if rendering.surface.hides(assistant_node):
            continue
        indices = decision_input_indices(trace, record)
        if not set(indices) <= keyed.keys():
            # A visibility/selection boundary removes the whole exchange, never
            # recovers its hidden result from the raw Journal.
            last_skill_name = None
            consecutive_skill_loads = 0
            continue
        dispositions = {item.call_id: item for item in record.dispositions}
        results = []
        rendered_results: list[tuple[HistoryNode, HistoryBlockRole]] = []
        skill_notices = []
        for call_id, result_node in zip(record.assistant.call_ids, result_nodes, strict=True):
            effective_result = result_node
            role: HistoryBlockRole = "tool_result"
            selected = next((index for index in reversed(indices)
                             if (key := input_identity(trace.inputs[index])) is not None and key.action_id == call_id), None)
            item = keyed[selected] if selected is not None else None
            skill_name = _successful_skill_name(item)
            if skill_name != last_skill_name:
                last_skill_name = skill_name
                consecutive_skill_loads = 0
            if skill_name is not None:
                consecutive_skill_loads += 1
                if consecutive_skill_loads in (3, 5, 8):
                    skill_notices.append(prompts.render("skills.repeat_notice", skill_name=skill_name,
                                                       count=consecutive_skill_loads))
            if item is not None:
                content = (_paired_rejection_content(item.observation, record.assistant, call_id, prompts)
                           if isinstance(item.observation, DecisionFeedback)
                           else render_interaction_input(item, prompts=prompts, native_tool_result=True))
                if isinstance(item.observation, ActionObservation):
                    rejection = item.observation.tool_rejection
                    if rejection is not None and rejection.phase == "before_dispatch":
                        role = "tool_feedback"
                    else:
                        content, effective_result = rendering.result(result_node, content, prompts,
                            eligible=item.observation.status in {"succeeded", "failed", "cancelled"})
                    materials = (render_interaction_input(artifacts[ref], prompts=prompts)
                                 for ref in published.get(call_id, ()) if ref in artifacts)
                    content = "\n\n".join((content, *materials))
                elif isinstance(item.observation, DecisionFeedback):
                    role = "tool_feedback"
                results.append(ModelToolResult(call_id=call_id, content=content))
                consumed.add(selected)
            elif call_id in dispositions:
                disposition = dispositions[call_id]
                snapshot = todo_snapshots.get(disposition.todo_ref) if disposition.todo_ref is not None else None
                content = render_control_disposition(disposition, prompts=prompts, trace=trace, todo=snapshot)
                shows_current_todo = (todo is not None and snapshot is not None and snapshot.ref == todo.ref
                                      and result_node not in rendering.surface.pruned)
                if not shows_current_todo:
                    content, effective_result = rendering.result(result_node, content, prompts,
                        eligible=disposition.status == "accepted")
                results.append(ModelToolResult(call_id=call_id, content=content))
                current_todo_visible |= shows_current_todo
            elif any(item.action_id == call_id for item in trace.accepted_tool_requests):
                raise ConversationOperationConflict("原生工具调用仍缺少已接受执行的恢复结果")
            elif record.blocked_by is not None and (
                rejected := next((index for index in indices if input_identity(trace.inputs[index]) == record.blocked_by), None)
            ) is not None:
                feedback = keyed[rejected].observation
                if not isinstance(feedback, DecisionFeedback):
                    raise ConversationOperationConflict("原生调用的拒绝记录类型不正确")
                results.append(ModelToolResult(call_id=call_id,
                    content=_paired_rejection_content(feedback, record.assistant, call_id, prompts)))
                consumed.add(rejected)
                role = "tool_feedback"
            else:
                raise ConversationOperationConflict("原生工具调用缺少真实结果或拒绝，不能续接")
            rendered_results.append((effective_result, role))
        for protocol_index, exchange in enumerate(record.protocol_exchanges, offset + len(exchanges)):
            rendering.bind(protocol_index, assistant_node, "assistant")
            for ordinal in range(len(exchange.results)):
                rendering.bind(protocol_index, assistant_node, f"result:{ordinal}", role="protocol_repair")
        exchanges.extend(record.protocol_exchanges)
        # A real assistant-only answer/rejection is also a complete exchange.
        # Empty call IDs retain the original body and require no tool result.
        feedback = tuple(index for index in indices if index not in consumed)
        position = offset + len(exchanges)
        rendering.bind(position, assistant_node, "assistant")
        for ordinal, (node, role) in enumerate(rendered_results):
            rendering.bind(position, node, f"result:{ordinal}", role=role)
        for ordinal, index in enumerate(feedback):
            rendering.bind(position, HistoryNode(turn_id=trace.turn_id, kind="feedback", ordinal=index), f"feedback:{ordinal}")
        exchanges.append(ModelToolExchange(assistant=record.assistant, results=tuple(results),
            runtime_feedback=(*(render_interaction_input(keyed[index], prompts=prompts) for index in feedback), *skill_notices)))
        answer = next((item for item in trace.questions if item.step_no == record.step_no and item.answer is not None), None)
        if answer is not None:
            node = HistoryNode(turn_id=trace.turn_id, kind="question_answer", step_no=record.step_no, call_id=answer.call_id)
            rendering.bind(offset + len(exchanges), node)
            exchanges.append(ModelUserHistoryMessage(user_text=answer.answer))
        emitted_turns.add(record.step_no)
        consumed.update(feedback)
    if supplement is not None:
        for item in (supplement, *steering):
            rendering.bind(offset + len(exchanges), HistoryNode(turn_id=trace.turn_id, kind="steer",
                step_no=item.after_step, call_id=item.client_request_id))
            exchanges.append(ModelUserHistoryMessage(user_text=item.text))
    # A submission records the answer decoded from its original decision.
    # Omit its second rendering only when that Run's original exchange is visible.
    remaining = tuple(
        item for item in visible
        if item.source is None or item.source.turn_id != trace.turn_id
        or (item.source.ordinal not in consumed and not (isinstance(item.observation, SubmittedFinal)
            and item.observation.resource_ref.revision in emitted_turns))
    )
    return tuple(exchanges), remaining, current_todo_visible



def prior_analysis_turns(
    trace: InteractionTrace, candidates: Sequence[InteractionTrace],
) -> tuple[InteractionTrace, ...]:
    """Exclude the current turn from the Journal's scoped timeline."""
    return tuple(source for source in candidates if source.turn_id != trace.turn_id)


def project_conversation_history(
    trace: InteractionTrace, previous: Sequence[InteractionTrace], visible: Sequence[ProjectedInteractionInput],
    *, prompts: PromptCatalog, rendering: _HistoryRendering,
    todo: TodoSnapshot | None = None,
) -> tuple[tuple[ModelHistoryEntry, ...], tuple[ProjectedInteractionInput, ...], bool]:
    """Place prior complete exchanges before their displayed final answer."""
    exchanges: list[ModelHistoryEntry] = []
    remaining = tuple(visible)
    predecessor_todo_visible = False
    snapshots = control_todo_snapshots((*previous, trace), todo)
    indices = task_message_indices(trace, previous)
    for source in previous:
        # These Runtime facts are from an already scoped, exact predecessor.
        # Keep them on their original exchange, never in current pending feedback.
        feedback = tuple(ProjectedInteractionInput(observation=item,
            source=HistoryNode(turn_id=source.turn_id, kind="feedback", ordinal=index))
            for index, item in enumerate(source.inputs) if isinstance(item, DecisionFeedback))
        history, projected, todo_visible = project_model_history(
            source, (*remaining, *feedback), prompts=prompts,
            todo=todo, todo_snapshots=snapshots, rendering=rendering, offset=len(exchanges))
        predecessor_todo_visible |= todo_visible
        history = _with_prefix_summary(history, source.turn_id, rendering, len(exchanges), prompts)
        previous_feedback = {item.source for item in feedback}
        remaining = tuple(item for item in projected if item.source not in previous_feedback)
        # The request's stable system prefix occupies position zero.
        position = indices.index(len(source.messages)) + 1
        exchanges.extend(item.model_copy(update={"before_message_index": position}) for item in history)
    history, remaining, todo_visible = project_model_history(trace, remaining, prompts=prompts,
        todo=todo, todo_snapshots=snapshots, rendering=rendering, offset=len(exchanges))
    history = _with_prefix_summary(history, trace.turn_id, rendering, len(exchanges), prompts)
    return (*exchanges, *history), remaining, todo_visible or predecessor_todo_visible


def _delivered_native_answer(trace: InteractionTrace) -> ModelAssistantMessage | None:
    final = trace.final_message
    if final is None or final.disposition != "answer":
        return None
    submission = next((item for item in reversed(trace.inputs) if isinstance(item, SubmittedFinal)), None)
    if submission is None or submission.final != final:
        return None
    assistant = next((record.assistant for record in trace.main_steps
                      if record.step_no == submission.resource_ref.revision), None)
    if assistant is None or assistant.call_ids or assistant.visible_text != final.message:
        return None
    return assistant


def omit_replayed_delivered_answers(
    trace: InteractionTrace, previous: Sequence[InteractionTrace],
    messages: list[dict[str, Any]], history: tuple[ModelHistoryEntry, ...],
) -> tuple[list[dict[str, Any]], tuple[ModelHistoryEntry, ...], tuple[int, ...]]:
    """Keep one visible delivered answer, preferring its original native message."""
    positions = {index: position for position, index in enumerate(task_message_indices(trace, previous), 1)}
    delivered_answers: dict[int, ModelAssistantMessage] = {}
    for source in previous:
        assistant = _delivered_native_answer(source)
        position = positions[len(source.messages)]
        if assistant is not None and messages[position] == {"role": "assistant", "content": assistant.visible_text}:
            delivered_answers[position] = assistant

    # A summary or visibility filter can remove the native exchange before this merge.
    omitted = {position for exchange in history if isinstance(exchange, ModelToolExchange)
               and (position := exchange.before_message_index) is not None
               and delivered_answers.get(position) == exchange.assistant}
    if not omitted:
        return messages, history, ()

    ordered_omitted = sorted(omitted)
    projected_messages = [message for position, message in enumerate(messages) if position not in omitted]
    projected_history = tuple(
        exchange.model_copy(update={"before_message_index": position - bisect_left(ordered_omitted, position)})
        if (position := exchange.before_message_index) is not None else exchange
        for exchange in history
    )
    return projected_messages, projected_history, tuple(ordered_omitted)


def history_summary_context(checkpoint: HistoryCompactionCheckpoint, prompts: PromptCatalog) -> str:
    coverage = "\n".join(prompts.render("conversation.context.history_coverage",
        run_ref=item.run_ref, turn=item.through_turn,
        delivery=prompts.get("conversation.context.history.delivered" if item.includes_final
                             else "conversation.context.history.partial").template)
        for item in checkpoint.sources)
    return prompts.render("conversation.history.summary_view", summary=checkpoint.working_summary, coverage=coverage)


def _with_prefix_summary(history, run_ref, rendering: _HistoryRendering, offset: int, prompts):
    summary = rendering.surface.summary
    if not history or summary is None or summary.partial_turn != run_ref:
        return history
    rendering.bind(offset, summary.node, "context:0", role="summary_body")
    first = history[0].model_copy(update={"context_before": (
        history_summary_context(summary.checkpoint, prompts), *history[0].context_before)})
    return (first, *history[1:])


def active_history_checkpoint(
    trace: InteractionTrace, previous: Sequence[InteractionTrace],
) -> HistoryCompactionCheckpoint | None:
    """The most recent scoped projection covers all predecessor runs together."""
    active = fold_history((*previous, trace)).summary
    return active.checkpoint if active is not None else None
