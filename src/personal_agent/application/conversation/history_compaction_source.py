"""Select and bind complete, run-scoped history prefixes for summarization."""
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from hashlib import sha256
import json

from personal_agent.application.artifacts.models import TextPosition
from personal_agent.application.artifacts.text_coordinates import TextCoordinates
from personal_agent.capabilities.contracts.model import ModelAssistantMessage
from personal_agent.kernel.prompt_registry import PromptCatalog

from .interaction_projection import ProjectedInteractionInput, render_interaction_input
from .context_materialization import materialize_interaction_inputs
from .history_models import HistoryCompactionCheckpoint, HistoryNode, HistoryPrune, HistoryRunCoverage
from .model_history import decision_input_indices, input_identity, render_control_disposition
from .models import (
    AcceptedArtifactToolRequest, AcceptedBashToolRequest, AcceptedWorkspaceEditToolRequest, ActionObservation,
    InteractionInput, InteractionTrace, ModelDecisionRecord,
)
from .skills import LOAD_SKILL_CAPABILITY


def history_digest(value: object) -> str:
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode("utf-8")).hexdigest()


def main_decisions(trace: InteractionTrace) -> tuple[ModelDecisionRecord, ...]:
    return tuple(record for record in trace.model_decisions
                 if record.step_no is not None
                 and record.assistant is not None and record.consumed)


def decision_source(trace: InteractionTrace, record: ModelDecisionRecord) -> dict:
    # Summaries need observable choices and results, not provider-private reasoning.
    assistant = {key: value for key, value in record.assistant.payload.items()
                 if key in {"role", "content", "tool_calls"}}
    todo_refs = {item.todo_ref for item in record.dispositions if item.todo_ref is not None}
    review_calls = {item.call_id for item in record.dispositions if item.operation == "exit_plan_mode"}
    source = {
        "decision_turn": record.step_no,
        "assistant": assistant,
        "protocol_exchanges": [{"assistant": {
            key: value for key, value in exchange.assistant.payload.items()
            if key in {"role", "content", "tool_calls"}},
            "results": [item.model_dump(mode="json") for item in exchange.results],
            "runtime_feedback": exchange.runtime_feedback} for exchange in record.protocol_exchanges],
        "results_and_feedback": [trace.inputs[index].model_dump(mode="json")
                                 for index in decision_input_indices(trace, record)],
        "dispositions": [
            item.model_dump(mode="json", exclude_none=True)
            for item in record.dispositions
        ],
    }
    if question := next((item for item in trace.questions if item.step_no == record.step_no), None):
        source["question"] = question.model_dump(mode="json", exclude_none=True)
    if todo_refs:
        source["todo_revisions"] = [todo.model_dump(mode="json") for todo in trace.todo_revisions if todo.ref in todo_refs]
    if review_calls and trace.plan_mode is not None:
        source["plan_reviews"] = [review.model_dump(mode="json") for review in trace.plan_mode.reviews
                                  if review.call_id in review_calls]
        source["plan_decisions"] = [vote.model_dump(mode="json") for vote in trace.plan_mode.decisions
                                    if vote.call_id in review_calls]
    return source


def run_source(trace: InteractionTrace, through_turn: int, includes_final: bool,
               *, after_turn: int = 0) -> dict:
    return {
        "run_ref": trace.turn_id,
        "request": trace.messages[-1].model_dump(mode="json"),
        **({"goal_creation": {"role": "user", "content": trace.direct_goal_command}}
           if trace.direct_goal_command is not None else {}),
        "decisions": [decision_source(trace, record) for record in main_decisions(trace)
                      if after_turn < record.step_no <= through_turn],
        "delivered_result": trace.final_message.model_dump(mode="json")
                            if includes_final and trace.final_message is not None else None,
        "delivered": includes_final,
    }


def snapshot_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _snapshot_field_start(mapping: dict, field: str) -> int:
    preceding = {key: value for key, value in mapping.items() if key < field}
    # Replace the closing brace with a comma and space before the next key.
    key_start = len(snapshot_json(preceding)) + 1 if preceding else 1
    return key_start + len(snapshot_json(field)) + len(": ")


def snapshot_result_positions(
    content: str, exported: list[dict],
) -> dict[tuple[str, int, int], TextPosition]:
    """Find receipt starts by their structural path in the immutable JSON export."""
    if snapshot_json(exported) != content:
        return {}
    lines = TextCoordinates(content).lines
    positions = {}
    run_start = 1
    for run in exported:
        decision_start = run_start + _snapshot_field_start(run, "decisions") + 1
        for decision in run["decisions"]:
            result_start = decision_start + _snapshot_field_start(decision, "results_and_feedback") + 1
            for index, result in enumerate(decision["results_and_feedback"]):
                if result["kind"] == "tool_result" and result["status"] == "succeeded":
                    line = lines[bisect_right(lines, result_start, key=lambda line: line.start_offset) - 1]
                    positions[run["run_ref"], decision["decision_turn"], index] = TextPosition(
                        line=line.line, column=result_start - line.start_offset + 1)
                result_start += len(snapshot_json(result)) + len(", ")
            decision_start += len(snapshot_json(decision)) + len(", ")
        run_start += len(snapshot_json(run)) + len(", ")
    return positions


def bind_coverage(trace: InteractionTrace, through_turn: int, includes_final: bool) -> HistoryRunCoverage:
    return HistoryRunCoverage(run_ref=trace.turn_id, through_turn=through_turn,
        includes_final=includes_final, source_digest=history_digest(run_source(trace, through_turn, includes_final)))


def select_coverage(
    sources: Sequence[InteractionTrace], previous: HistoryCompactionCheckpoint | None,
) -> tuple[HistoryRunCoverage, ...]:
    """Keep the active tail and pending operations; completed runs are compactable."""
    old = {item.run_ref: item for item in previous.sources} if previous else {}
    selected = []
    for source in sources:
        records = main_decisions(source)
        if not records:
            continue
        if source.final_message is not None:
            end = records[-1].step_no
        else:
            costs = [len(json.dumps(decision_source(source, record), ensure_ascii=True))
                     for record in records]
            tail_budget, kept, boundary = sum(costs) * 0.16, 0, len(records)
            while boundary and (kept < tail_budget or len(records) - boundary < 2):
                boundary -= 1
                kept += costs[boundary]
            pending = {item.action_id for item in source.accepted_tool_requests
                       if ((isinstance(item, (AcceptedArtifactToolRequest, AcceptedWorkspaceEditToolRequest))
                            and item.receipt is None and item.failure is None)
                           or (isinstance(item, AcceptedBashToolRequest) and item.receipt is None))}
            pending.update(item.action_id for item in source.experiment_records
                           if item.receipt is None or item.receipt.status == "unknown")
            for index, record in enumerate(records):
                if pending.intersection(record.assistant.call_ids):
                    boundary = min(boundary, index)
            end = records[boundary - 1].step_no if boundary else 0
        prior = old.get(source.turn_id)
        if not end or (prior is not None and end < prior.through_turn):
            if prior is not None:
                selected.append(prior)
            continue
        selected.append(bind_coverage(source, end, source.final_message is not None))
    return tuple(selected)


def _assistant_history(assistant: ModelAssistantMessage, *, prompts: PromptCatalog,
                       compacted_todo_calls: set[str] | None = None) -> tuple[str, ...]:
    parts = []
    if text := assistant.visible_text:
        parts.append(prompts.render("conversation.context.history_assistant", text=text))
    for call in assistant.payload.get("tool_calls") or ():
        if compacted_todo_calls and call["id"] in compacted_todo_calls:
            continue
        function = call.get("function")
        if isinstance(function, dict):
            parts.append(prompts.render("conversation.context.history_call", call_id=call["id"],
                tool_name=function.get("name", ""), arguments=function.get("arguments", "")))
    return tuple(parts)


def _summarizer_observation(item: InteractionInput, *, prompts: PromptCatalog, prune: HistoryPrune | None) -> str:
    if prune is not None:
        return prompts.render("conversation.context.history_protocol_result", call_id=prune.target.call_id,
                              text=prune.shortened_text)
    projected, = materialize_interaction_inputs((item,), actions=(), prompts=prompts)
    if isinstance(projected, ActionObservation):
        if projected.todo_item is not None:
            projected = projected.model_copy(update={"todo_item": None})
        if projected.capability_id == LOAD_SKILL_CAPABILITY and projected.status == "succeeded":
            content = render_interaction_input(ProjectedInteractionInput(observation=projected),
                prompts=prompts, native_tool_result=True)
            return prompts.render("conversation.context.history_protocol_result", call_id=projected.action_id,
                                  text=content)
        retrieval = projected.payload.get("retrieval")
        if isinstance(retrieval, dict):
            projected = projected.model_copy(update={"payload": {
                **projected.payload, "retrieval": {key: value for key, value in retrieval.items() if key != "read_more"},
            }})
    return render_interaction_input(ProjectedInteractionInput(observation=projected), prompts=prompts)


def _summarizer_decision(
    trace: InteractionTrace, record: ModelDecisionRecord, *, prompts: PromptCatalog, pruned: Mapping[HistoryNode, HistoryPrune],
) -> str:
    parts = [prompts.render("conversation.context.history_decision", turn=record.step_no)]
    for exchange in record.protocol_exchanges:
        parts.extend(_assistant_history(exchange.assistant, prompts=prompts))
        parts.extend(prompts.render("conversation.context.history_protocol_result",
            call_id=result.call_id, text=result.content) for result in exchange.results)
        parts.extend(exchange.runtime_feedback)
    assert record.assistant is not None
    completed_todo_calls = {item.call_id for item in record.dispositions if item.todo_ref is not None}
    parts.extend(_assistant_history(record.assistant, prompts=prompts, compacted_todo_calls=completed_todo_calls))
    parts.extend(_summarizer_observation(trace.inputs[index], prompts=prompts,
                 prune=pruned.get(HistoryNode(turn_id=trace.turn_id, kind="result", step_no=record.step_no,
                                             call_id=key.action_id)) if (key := input_identity(trace.inputs[index])) is not None else None)
                 for index in decision_input_indices(trace, record))
    for disposition in record.dispositions:
        if disposition.todo_ref is not None:
            todo = next((snapshot for snapshot in trace.todo_revisions if snapshot.ref == disposition.todo_ref), None)
            if todo is not None:
                items = [{"status": item.status, **({"content": item.content}
                         if todo.artifact_ref is None or item.status == "in_progress" else {})}
                         for item in todo.items]
                parts.append(prompts.render("conversation.todo.summary_progress",
                    items=json.dumps(items, ensure_ascii=False, separators=(",", ":"))))
            continue
        prune = pruned.get(HistoryNode(turn_id=trace.turn_id, kind="result", step_no=record.step_no,
                                      call_id=disposition.call_id))
        text = (prune.shortened_text if prune is not None
                else render_control_disposition(disposition, prompts=prompts, trace=trace))
        parts.append(prompts.render("conversation.context.history_protocol_result", call_id=disposition.call_id, text=text))
    if question := next((item for item in trace.questions if item.step_no == record.step_no and item.answer is not None), None):
        parts.append(json.dumps({"role": "user", "content": question.answer}, ensure_ascii=False))
    return "\n\n".join(parts)


def render_history_run(
    trace: InteractionTrace, coverage: HistoryRunCoverage, *, after_turn: int, pruned: Mapping[HistoryNode, HistoryPrune],
    prompts: PromptCatalog,
) -> str:
    """Build only the model view. Snapshot export keeps the original typed data."""
    key = "conversation.context.history_goal_round" if trace.goal_round is not None else "conversation.context.history_run"
    parts = [prompts.render(key, run_ref=coverage.run_ref, question=trace.messages[-1].content)]
    if trace.direct_goal_command is not None:
        parts.append(prompts.render("conversation.context.history_run",
                                    run_ref=coverage.run_ref, question=trace.direct_goal_command))
    parts.extend(_summarizer_decision(trace, record, prompts=prompts, pruned=pruned)
                 for record in main_decisions(trace)
                 if after_turn < record.step_no <= coverage.through_turn)
    final = trace.final_message
    if coverage.includes_final and final is not None:
        parts.append(prompts.render("conversation.context.history_final", disposition=final.disposition, text=final.message))
    else:
        parts.append(prompts.get("conversation.context.history.partial").template)
    return "\n\n".join(parts)
