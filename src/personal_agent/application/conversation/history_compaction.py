"""Conversation-local history selection, immutable export and checkpoint activation."""
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import partial
from hashlib import sha256

from pydantic import ValidationError

from personal_agent.application.artifacts.models import artifact_file_path
from personal_agent.capabilities.contracts.model import (
    ModelActionDefinition, ModelAssistantMessage, ModelCapacityCheck, ModelCapacityRefused, ModelInvocationUnavailable, StructuredModelRequest,
    StructuredModelResponse, StructuredOutputFailure, sealed_context_projection_ref,
)
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS

from .analysis_tasks import task_message_indices, task_traces
from .artifact_sources import input_resource_refs, tool_result_artifact_refs
from .context_materialization import FILE_READ_CAPABILITIES, READ_FILE_CAPABILITY, file_read_actions
from .errors import ConversationFailure, ConversationOperationConflict
from .file_search import GrepFileArguments
from .history_compaction_source import (
    history_digest, main_decisions, render_history_run, run_source, select_coverage,
    snapshot_json, snapshot_result_positions,
)
from .history_fold import HistoryFold, fold_history, step_nodes
from .history_models import (
    HistoryActivation, HistoryBlockBinding, HistoryCompactionCheckpoint, HistoryNode, HistoryRunCoverage,
    HistorySummary, HistorySummaryLayout, HistoryTurnPosition, InvocationHistoryBinding,
)
from .history_tool_pruning import ToolResultPruner
from .interaction_projection import ProjectedInteractionInput
from .model_history import (
    HistoryPromptAddition,
    LoopHistoryInput,
    LoopHistoryView,
    active_history_checkpoint,
    decision_input_indices,
    history_summary_context,
    input_identity,
    prior_analysis_turns,
    read_loop_history,
)
from .models import ActionObservation, DecisionFeedback, InteractionTrace, ModelDecisionRecord
from .ports import ConversationRevisionStore, InteractionArtifactPort
from .request_hooks import (
    ConversationContextHooks,
    DecisionCapacityMeter,
    GenerateContextModel,
    LoopDecisionProjection,
    OverflowRecovery,
    RecordContextUsage,
    RequestPreparation,
    hookimpl,
)

# Keep source descriptions small even when a call includes a document body.
_MAX_SOURCE_ARGUMENT_CHARS = 512
_DEFAULT_COMPACTION_HEADROOM = 65_536


def history_pressure_limit(capacity: ModelCapacityCheck) -> int:
    message_budget = capacity.context_window_tokens - capacity.output_reserve_tokens - capacity.protocol_reserve_tokens
    # A small route must still leave enough room for the working context.
    headroom = min(_DEFAULT_COMPACTION_HEADROOM, message_budget // 5)
    return min(capacity.context_window_tokens * 4 // 5, message_budget - headroom)


def history_input_pressure(capacity: ModelCapacityCheck, sources: Sequence[InteractionTrace]) -> int:
    """Price the current input from the latest matching measured wire request."""
    estimate = capacity.estimated_input_tokens
    if capacity.envelope_sha256 is None:
        return estimate
    latest = next((composition for source in reversed(sources)
                   for composition in reversed(source.context_composition)
                   if composition.input_tokens is not None), None)
    if latest is None or latest.capacity is None or latest.input_tokens is None:
        return estimate
    previous = latest.capacity
    if (previous.envelope_sha256 != capacity.envelope_sha256
            or previous.provider_host != capacity.provider_host or previous.model != capacity.model
            or previous.estimator_version != capacity.estimator_version):
        return estimate
    return estimate + max(0, latest.input_tokens - previous.estimated_input_tokens)


@dataclass(frozen=True, slots=True)
class HistoryProjection:
    inputs: tuple[ProjectedInteractionInput, ...]
    recovery: str


@dataclass(frozen=True, slots=True)
class _ValidatedHistory:
    checkpoint: HistoryCompactionCheckpoint
    exported: list[dict]
    content: str


def _source_arguments(assistant: ModelAssistantMessage | None, action_id: str) -> str | None:
    if assistant is None:
        return None
    for call in assistant.payload.get("tool_calls") or ():
        if call["id"] == action_id:
            function = call.get("function")
            arguments = function.get("arguments") if isinstance(function, dict) else None
            if isinstance(arguments, str) and len(arguments) <= _MAX_SOURCE_ARGUMENT_CHARS:
                return arguments
            break
    return None


def _snapshot_search_keyword(content: str, snapshot_path: str, observation: ActionObservation) -> str | None:
    # The call ID also occurs in the assistant message. Match the receipt's JSON prefix.
    keyword = snapshot_json({"action_id": observation.action_id, "capability_id": observation.capability_id})[:-1]
    try:
        GrepFileArguments(file_path=snapshot_path, keyword=keyword)
    except ValidationError:
        return None
    matches = re.finditer(re.escape(keyword), content, flags=re.IGNORECASE)
    first = next(matches, None)
    return keyword if first is not None and next(matches, None) is None else None


def _digest(value: object) -> str:
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode("utf-8")).hexdigest()


def bind_history_context(
    *, journal: ConversationRevisionStore, artifacts: InteractionArtifactPort, generate: GenerateContextModel,
    record_usage: RecordContextUsage, prompts: PromptCatalog, pruner: ToolResultPruner | None,
) -> ConversationContextHooks:
    plugin = HistoryCompactor(journal=journal, artifacts=artifacts, generate=generate,
        record_usage=record_usage, prompts=prompts, pruner=pruner)
    return ConversationContextHooks(
        plugins=(plugin,),
        read_history=plugin.read_decision_history,
        validate_history_resource=plugin.validate_history_resource,
    )


class HistoryCompactor:
    """The journal owns facts and usage; this collaborator owns only their input view."""

    def __init__(self, *, journal: ConversationRevisionStore,
                 artifacts: InteractionArtifactPort,
                 generate: GenerateContextModel,
                 record_usage: RecordContextUsage,
                 pruner: ToolResultPruner | None,
                 prompts: PromptCatalog = DEFAULT_PROMPTS) -> None:
        self.pruner = pruner
        self.journal, self.artifacts = journal, artifacts
        self.generate, self.record_usage = generate, record_usage
        self._prompts = prompts

    @hookimpl(trylast=True)
    def prepare_decision(self, event: RequestPreparation) -> LoopDecisionProjection:
        run_ref, build, refresh, measure = event.turn_id, event.build, event.refresh, event.measure
        for attempt in range(3):
            current = build()
            capacity, refusal = self._measure_candidate(current, measure)
            if capacity is None:
                return current.with_capacity(None)
            pressure = history_input_pressure(capacity, current.sources)
            if pressure >= history_pressure_limit(capacity) and attempt == 0:
                eligible = self.pruner.candidates(current.sources) if self.pruner else frozenset()
                if eligible:
                    pruned = build(history_reader=partial(self.read_decision_history, prune_eligible=eligible))
                    if pruned.candidate_prunes:
                        reduced, reduced_refusal = self._measure_candidate(pruned, measure)
                        if reduced is not None and reduced.estimated_input_tokens < capacity.estimated_input_tokens:
                            owner = pruned.sources[-1]
                            activation = HistoryActivation(predecessor=pruned.history.activation_digest,
                                revision=owner.revision + 1, pruning=pruned.candidate_prunes)
                            self._activate(owner, pruned.sources, activation)
                            current = build()
                            capacity, refusal = reduced, reduced_refusal
                            pressure = history_input_pressure(capacity, current.sources)
            if (pressure >= history_pressure_limit(capacity)
                    and attempt < 2 and self.has_safe_prefix(run_ref)):
                baseline = capacity.estimated_input_tokens

                def verify_reduction(candidate: HistoryActivation) -> None:
                    reader = partial(self.read_decision_history, candidate=candidate)
                    reduced, _ = self._measure_candidate(build(history_reader=reader, refresh_inputs=True), measure)
                    if reduced is None or reduced.estimated_input_tokens >= baseline:
                        raise ValueError(self._prompts.render("conversation.history.summary_incomplete"))

                try:
                    self.compact(run_ref, verify_reduction=verify_reduction)
                except ModelCapacityRefused:
                    raise
                except (ValueError, OSError, ConversationOperationConflict) as failure:
                    raise ConversationFailure(self._prompts.render('conversation.service.history_summary_inactive', failure=failure),
                        reason_code="context_capacity_exceeded", failure_stage="model_capacity") from failure
                refresh()
                continue
            if refusal is not None:
                raise refusal
            return current.with_capacity(capacity, history_input_pressure_tokens=pressure)
        raise ConversationOperationConflict("history compaction exhausted without a final request")

    @hookimpl(trylast=True)
    def recover_overflow(self, event: OverflowRecovery) -> LoopDecisionProjection | None:
        run_ref, build, measure = event.turn_id, event.build, event.measure
        baseline, rejected_activation = event.baseline, event.rejected_activation
        def reduced(projection: LoopDecisionProjection) -> LoopDecisionProjection | None:
            capacity, refusal = self._measure_candidate(projection, measure)
            if refusal is not None or capacity is None or capacity.estimated_input_tokens >= baseline:
                return None
            return projection.with_capacity(capacity, history_input_pressure_tokens=history_input_pressure(
                capacity, projection.sources))

        current = build()
        if current.history.activation_digest != rejected_activation:
            return reduced(current)
        eligible = self.pruner.candidates(current.sources) if self.pruner else frozenset()
        if eligible:
            pruned = build(history_reader=partial(self.read_decision_history, prune_eligible=eligible))
            if pruned.candidate_prunes and reduced(pruned) is not None:
                owner = pruned.sources[-1]
                activation = HistoryActivation(predecessor=pruned.history.activation_digest,
                    revision=owner.revision + 1, pruning=pruned.candidate_prunes)
                self._activate(owner, pruned.sources, activation)
                return reduced(build())
        if not self.has_safe_prefix(run_ref):
            return None

        def verify_reduction(activation: HistoryActivation) -> None:
            reader = partial(self.read_decision_history, candidate=activation)
            if reduced(build(history_reader=reader, refresh_inputs=True)) is None:
                raise ValueError(self._prompts.render("conversation.history.summary_incomplete"))

        self.compact(run_ref, verify_reduction=verify_reduction)
        return reduced(build())

    @staticmethod
    def _measure_candidate(
        projection: LoopDecisionProjection,
        measure: DecisionCapacityMeter,
    ) -> tuple[ModelCapacityCheck | None, ModelCapacityRefused | None]:
        try:
            return measure(projection.request), None
        except ModelCapacityRefused as error:
            if error.reason_code != "context_capacity_exceeded" or error.check is None:
                raise
            return error.check, error

    def read_decision_history(
        self, context: LoopHistoryInput, *, candidate: HistoryActivation | None = None,
        prune_eligible: frozenset[tuple[str, int]] = frozenset(),
    ) -> LoopHistoryView:
        surface = fold_history((*context.previous_turns, context.trace), candidate=candidate)
        if surface.summary is None:
            return read_loop_history(context, surface=surface, prune_eligible=prune_eligible)
        context = self._project_messages(context, surface.summary)
        projection = self.project(context.trace, context.observations, surface=surface, actions=context.actions)
        additions = ()
        if projection.recovery:
            prompt = self._prompts.get("conversation.history.result_locations")
            additions = (HistoryPromptAddition(prompt.version, projection.recovery, surface.summary.node),)
        return read_loop_history(replace(context, observations=projection.inputs),
            surface=surface, prune_eligible=prune_eligible, prompt_additions=additions)

    def validate_history_resource(self, trace: InteractionTrace, ref: ResourceRef) -> None:
        checkpoint = active_history_checkpoint(trace, self._sources(trace)[:-1])
        if checkpoint is not None and ref in (*checkpoint.prior_snapshot_refs, checkpoint.snapshot_ref):
            self.validate(trace)

    def _sources(self, trace: InteractionTrace) -> tuple[InteractionTrace, ...]:
        return (*prior_analysis_turns(trace, task_traces(trace, self.journal)), trace)

    def has_safe_prefix(self, run_ref: str) -> bool:
        trace = self.journal.get(run_ref)
        previous = self.validate(trace)
        coverage = select_coverage(self._sources(trace), previous)
        return bool(coverage and (previous is None or coverage != previous.sources))

    def _activate(self, trace: InteractionTrace, branch: tuple[InteractionTrace, ...], edit: HistoryActivation,
                  *, consume_operation: str | None = None) -> None:
        scope = ExecutionScope(
            principal=trace.principal, turn_id=trace.turn_id,
            session_id=trace.session_id,
        )

        def activate(current: InteractionTrace) -> InteractionTrace:
            if edit in current.history_activations:
                return current
            if current.revision != trace.revision:
                raise ConversationOperationConflict(self._prompts.render("conversation.history.activation_conflict"))
            fold_history((*branch[:-1], current), candidate=edit)
            return current.model_copy(update={
                "revision": edit.revision, "history_activations": (*current.history_activations, edit),
                "model_decisions": tuple(record.model_copy(update={"consumed": True})
                    if record.operation == consume_operation and record.status == "decoded" else record
                    for record in current.model_decisions),
            })

        self.journal.update(scope, activate)

    def validate(self, trace: InteractionTrace,
                 candidate: HistoryCompactionCheckpoint | None = None) -> HistoryCompactionCheckpoint | None:
        validated = self._validated_history(trace, candidate)
        return validated.checkpoint if validated is not None else None

    def _validated_history(
        self, trace: InteractionTrace, candidate: HistoryCompactionCheckpoint | None,
    ) -> _ValidatedHistory | None:
        sources = self._sources(trace)
        checkpoint = candidate or active_history_checkpoint(trace, sources[:-1])
        if checkpoint is None:
            return None
        by_run = {source.turn_id: source for source in sources}
        if (checkpoint.run_ref not in by_run or checkpoint.snapshot_ref.owner != trace.principal
                or checkpoint.source_revision > by_run[checkpoint.run_ref].revision):
            raise ConversationOperationConflict(self._prompts.render("conversation.history.source_invalid"))
        if len({item.run_ref for item in checkpoint.sources}) != len(checkpoint.sources):
            raise ConversationOperationConflict(self._prompts.render("conversation.history.coverage_invalid"))
        exported = []
        for item in checkpoint.sources:
            source = by_run.get(item.run_ref)
            if source is None or not any(record.step_no == item.through_turn for record in main_decisions(source)):
                raise ConversationOperationConflict(self._prompts.render("conversation.history.decision_missing"))
            if item.includes_final and source.final_message is None:
                raise ConversationOperationConflict(self._prompts.render("conversation.history.source_invalid"))
            content = run_source(source, item.through_turn, item.includes_final)
            if history_digest(content) != item.source_digest:
                raise ConversationOperationConflict(self._prompts.render("conversation.history.source_changed"))
            exported.append(content)
        if history_digest(exported) != checkpoint.source_digest:
            raise ConversationOperationConflict(self._prompts.render("conversation.history.source_changed"))
        snapshot = self.artifacts.read_snapshot(checkpoint.snapshot_ref,
            principal=trace.principal, owner=trace.principal)
        if (sha256(snapshot.content.encode("utf-8")).hexdigest() != checkpoint.snapshot_digest
                or snapshot.content_digest != checkpoint.snapshot_digest
                or json.loads(snapshot.content) != exported):
            raise ConversationOperationConflict(self._prompts.render("conversation.history.snapshot_digest_invalid"))
        return _ValidatedHistory(checkpoint, exported, snapshot.content)

    def _summary_context(self, checkpoint: HistoryCompactionCheckpoint) -> str:
        return history_summary_context(checkpoint, self._prompts)

    def _project_messages(self, context: LoopHistoryInput, summary: HistorySummaryLayout) -> LoopHistoryInput:
        trace = context.trace
        turns = (*context.previous_turns, trace)
        sources = {source.turn_id: source for source in turns}
        indices = task_message_indices(trace, turns[:-1])
        result = [dict(message) for message in context.messages]
        mapping = list(context.message_sources)
        for ordinal, key in enumerate(summary.answer_slots):
            original = len(sources[key].messages)
            index = indices.index(original) + 1
            if index >= len(result) or result[index]["role"] != "assistant":
                raise ConversationOperationConflict(self._prompts.render("conversation.history.source_invalid"))
            uses_summary = summary.partial_turn is None and ordinal == len(summary.answer_slots) - 1
            result[index]["content"] = (self._summary_context(summary.checkpoint) if uses_summary
                                        else self._prompts.get("conversation.history.covered_answer").template)
            if mapping:
                mapping[index] = summary.node if uses_summary else summary.node.model_copy(
                    update={"kind": "placeholder", "ordinal": ordinal})
        return replace(context, messages=result, message_sources=tuple(mapping))

    def project(self, trace: InteractionTrace, visible: Sequence[ProjectedInteractionInput],
                *, surface: HistoryFold,
                actions: Sequence[ModelActionDefinition] = ()) -> HistoryProjection:
        if surface.summary is None:
            raise ConversationOperationConflict("历史摘要投影缺少已绑定布局")
        validated = self._validated_history(trace, surface.summary.checkpoint)
        if validated is None:
            raise ConversationOperationConflict("历史摘要原件校验未完成")
        checkpoint = validated.checkpoint
        snapshot_path = artifact_file_path(checkpoint.snapshot_ref)
        snapshot_readers = file_read_actions(actions)
        sources = self._sources(trace)
        published = {source.turn_id: tool_result_artifact_refs(source) for source in sources}
        visible_artifacts = set(input_resource_refs(item.observation for item in visible))
        covered: dict[HistoryNode, tuple[str, ModelDecisionRecord, int]] = {}
        protected = set()
        recent = main_decisions(trace)[-2:]
        for record in recent:
            protected.update(HistoryNode(turn_id=trace.turn_id, kind="feedback", ordinal=index)
                             for index in decision_input_indices(trace, record))
        for source in sources:
            for record in main_decisions(source):
                if not surface.hides(HistoryNode(turn_id=source.turn_id, kind="assistant", step_no=record.step_no)):
                    continue
                for ordinal, index in enumerate(decision_input_indices(source, record)):
                    observation = source.inputs[index]
                    if source.turn_id == trace.turn_id or not isinstance(observation, DecisionFeedback):
                        covered[HistoryNode(turn_id=source.turn_id, kind="feedback", ordinal=index)] = (
                            source.turn_id, record, ordinal)
        result = []
        artifact_sources = []
        positions = snapshot_result_positions(validated.content, validated.exported) if snapshot_readers else {}
        snapshot_reader = next((action for action in snapshot_readers if action.target_name == READ_FILE_CAPABILITY), None)
        for item in visible:
            observation = item.observation
            key = item.source if isinstance(observation, (ActionObservation, DecisionFeedback)) else None
            if key not in covered or key in protected:
                result.append(item)
                continue
            if not actions or not isinstance(observation, ActionObservation):
                continue
            run_ref, record, ordinal = covered[key]
            refs = input_resource_refs((observation,))
            outputs = tuple(ref for ref in published[run_ref].get(observation.action_id, ())
                            if ref in visible_artifacts and ref not in refs)
            position = positions.get((run_ref, record.step_no, ordinal))
            if (not refs and not outputs and (position is None
                              or observation.capability_id in FILE_READ_CAPABILITIES)):
                continue
            arguments = _source_arguments(record.assistant, observation.action_id)
            argument_context = (self._prompts.render("conversation.context.history_arguments", arguments=arguments)
                                if arguments is not None else "")
            source = dict(run_ref=run_ref, turn=record.step_no, action_id=observation.action_id,
                          source_tool=observation.capability_id)
            if snapshot_readers:
                for ref in (*refs, *outputs):
                    artifact_sources.append(self._prompts.render("conversation.context.history_artifact",
                        **source, file_path=artifact_file_path(ref),
                        readers=", ".join(reader.name for reader in snapshot_readers), arguments=argument_context))
            if refs or position is None or observation.capability_id in FILE_READ_CAPABILITIES:
                continue
            label = self._prompts.render("conversation.context.history_source", **source)
            if snapshot_reader is not None:
                artifact_sources.append(self._prompts.render("conversation.context.history_inline_read",
                    source=label, file_path=snapshot_path, reader=snapshot_reader.name,
                    line=position.line, column=position.column, arguments=argument_context))
                continue
            keyword = _snapshot_search_keyword(validated.content, snapshot_path, observation)
            if keyword is not None:
                artifact_sources.append(self._prompts.render("conversation.context.history_inline_search",
                    source=label, file_path=snapshot_path, reader=snapshot_readers[0].name,
                    keyword=keyword, arguments=argument_context))

        if snapshot_readers:
            artifact_sources.append(self._prompts.render("conversation.context.history_snapshot",
                file_path=snapshot_path, readers=", ".join(reader.name for reader in snapshot_readers)))
        recovery = (self._prompts.render("conversation.history.result_locations", locations="\n".join(artifact_sources))
                    if artifact_sources else "")
        return HistoryProjection(inputs=tuple(result), recovery=recovery)

    def record_response(self, run_ref: str, response: StructuredModelResponse) -> InteractionTrace:
        trace = self.journal.get(run_ref)
        scope = ExecutionScope(principal=trace.principal, turn_id=run_ref,
                               session_id=trace.session_id, task_id="history_context")
        return self.journal.update(scope, lambda latest: latest.model_copy(update={
            "revision": latest.revision + 1,
            "usage": self.record_usage(latest.usage, response),
        }))

    def record_failure(self, run_ref: str, error: Exception) -> None:
        responses = (*getattr(error, "prior_responses", ()),
                     *((error.response,) if getattr(error, "response", None) is not None else ()))
        for response in responses:
            self.record_response(run_ref, response)
        if isinstance(error, ModelInvocationUnavailable):
            trace = self.journal.get(run_ref)
            scope = ExecutionScope(principal=trace.principal, turn_id=run_ref,
                                   session_id=trace.session_id, task_id="history_context")
            self.journal.update(scope, lambda current: current.model_copy(update={
                "revision": current.revision + 1,
                "usage": current.usage.model_copy(update={"provider_usage_complete": False}),
            }))
        error.response = None
        error.prior_responses = ()

    def compact(self, run_ref: str, *, verify_reduction: Callable[[HistoryActivation], None] | None = None,
                ) -> HistoryCompactionCheckpoint:
        trace = self.journal.get(run_ref)
        sources = self._sources(trace)
        previous = self.validate(trace)
        coverage = select_coverage(sources, previous)
        if not coverage or (previous is not None and coverage == previous.sources):
            raise ValueError(self._prompts.render("conversation.history.no_closed_progress"))
        old = {item.run_ref: item for item in previous.sources} if previous else {}
        by_run = {source.turn_id: source for source in sources}
        surface = fold_history(sources)
        exported = [run_source(by_run[item.run_ref], item.through_turn, item.includes_final) for item in coverage]
        new_history = "\n\n".join(render_history_run(by_run[item.run_ref], item,
            after_turn=old[item.run_ref].through_turn if item.run_ref in old else 0,
            pruned=surface.pruned, prompts=self._prompts)
            for item in coverage if item != old.get(item.run_ref))
        source_digest = history_digest(exported)
        text = snapshot_json(exported)
        content_digest = sha256(text.encode("utf-8")).hexdigest()
        scope = ExecutionScope(principal=trace.principal, turn_id=run_ref,
            session_id=trace.session_id, task_id="history_context")
        snapshot_ref = self.artifacts.write_generated(owner=trace.principal, execution_scope=scope,
            producer_key=f"history:{run_ref}:{source_digest}", producer_ref=f"{run_ref}:history:{source_digest}",
            kind="conversation_history", content=text, content_digest=content_digest,
            source_artifact_refs=(), evidence_refs=(),
            limitations=(self._prompts.get("conversation.history.snapshot_limitation").template,))
        snapshot = self.artifacts.read_snapshot(snapshot_ref, principal=trace.principal, owner=trace.principal)
        if snapshot.content != text or snapshot.content_digest != content_digest:
            raise ConversationOperationConflict(self._prompts.render("conversation.history.export_incomplete"))
        prompt = self._prompts.get("conversation.history_compaction.direct")
        delivery = self._prompts.get("conversation.context.history.delivered"
            if trace.final_message is not None else "conversation.context.history.partial").template
        contents = self._prompts.render("conversation.context.history_input",
            question=trace.messages[-1].model_dump_json(),
            delivery=delivery, history=new_history, snapshot_id=artifact_file_path(snapshot_ref))
        if previous is not None:
            contents = self._prompts.render("conversation.context.history_previous_summary",
                summary=previous.working_summary) + "\n\n" + contents
        system = prompt.template
        version = f"{prompt.version}+skill-receipt-projection-v1+todo-status-projection-v1"
        messages = [{"role": "system", "content": system}, {"role": "user", "content": contents}]
        request = StructuredModelRequest(operation="conversation_history_compaction", version=version,
            consumer_key="conversation:history_compaction", messages=messages, output_type=HistorySummary,
            output_transport="native_tool", max_tokens=8192,
            context_projection_ref=sealed_context_projection_ref(purpose="conversation_history_compaction", messages=messages),
            metadata={"component": "conversation_history", "prompt_name": prompt.name})
        selection = _summary_selection(sources, surface, coverage, old)
        binding = InvocationHistoryBinding(
            position=tuple(HistoryTurnPosition(turn_id=turn.turn_id, revision=turn.revision) for turn in sources),
            activation_digest=surface.digest,
            blocks=(HistoryBlockBinding(section="messages", index=1, sources=selection.inputs),),
        )
        try:
            response = self.generate(request, run_ref, binding)
        except (ModelCapacityRefused, ModelInvocationUnavailable, StructuredOutputFailure) as error:
            self.record_failure(run_ref, error)
            raise
        paid = self.record_response(run_ref, response)
        summary = HistorySummary.model_validate(response.value).working_summary.strip()
        choices = (response.raw_response or {}).get("choices", ()) or ()
        original_size = len(json.dumps(new_history, ensure_ascii=True)) + len(
            json.dumps(previous.working_summary if previous else "", ensure_ascii=True))
        if (not summary or len(json.dumps(summary, ensure_ascii=True)) >= original_size
                or any(choice.get("finish_reason") == "length" for choice in choices)):
            raise ValueError(self._prompts.render("conversation.history.summary_incomplete"))
        if select_coverage(self._sources(paid), previous) != coverage or paid.history_compaction != trace.history_compaction:
            raise ConversationOperationConflict(self._prompts.render("conversation.history.source_changed"))
        checkpoint = HistoryCompactionCheckpoint(run_ref=run_ref, source_revision=trace.revision,
            source_digest=source_digest, sources=coverage, snapshot_ref=snapshot_ref,
            snapshot_digest=content_digest, working_summary=summary, prompt_version=version,
            prior_snapshot_refs=tuple(dict.fromkeys((*previous.prior_snapshot_refs, previous.snapshot_ref))) if previous else (),
            model=response.model, response_id=(response.raw_response or {}).get("id"),
            response_digest=_digest({"content": response.content, "model": response.model,
                                     "response_id": (response.raw_response or {}).get("id")}),
            previous_checkpoint_digest=_digest(previous.model_dump(mode="json")) if previous else None)
        activation = summary_activation(paid, surface, checkpoint, selection)
        if verify_reduction is not None:
            verify_reduction(activation)
        self._activate(paid, sources, activation, consume_operation=request.operation)
        return checkpoint


@dataclass(frozen=True, slots=True)
class _SummarySelection:
    targets: tuple[HistoryNode, ...]
    inputs: tuple[HistoryNode, ...]
    answer_slots: tuple[str, ...]


def _summary_selection(
    branch: tuple[InteractionTrace, ...], surface: HistoryFold, selected_coverage: tuple[HistoryRunCoverage, ...],
    prior: dict[str, HistoryRunCoverage],
) -> _SummarySelection:
    coverage = {item.run_ref: item for item in selected_coverage}
    targets: list[HistoryNode] = []
    sources = [HistoryNode(turn_id=branch[-1].turn_id, kind="user")]
    if surface.summary is not None:
        sources.append(surface.summary.node)
    answer_slots = []
    for turn in branch:
        if (selected := coverage.get(turn.turn_id)) is None:
            continue
        old = prior.get(turn.turn_id)
        read_new = selected != old
        if read_new:
            sources.append(HistoryNode(turn_id=turn.turn_id, kind="user"))
            if turn.direct_goal_command is not None:
                sources.append(HistoryNode(turn_id=turn.turn_id, kind="goal_command"))
        for decision in main_decisions(turn):
            if decision.step_no > selected.through_turn:
                break
            call_ids = decision.assistant.call_ids
            receipts = tuple(HistoryNode(turn_id=turn.turn_id, kind="feedback", ordinal=index)
                             for index in decision_input_indices(turn, decision)
                             if (origin := input_identity(turn.inputs[index])) is not None and origin.action_id not in call_ids)
            answers = tuple(HistoryNode(turn_id=turn.turn_id, kind="question_answer", step_no=item.step_no,
                                        call_id=item.call_id) for item in turn.questions
                            if item.step_no == decision.step_no and item.answer is not None)
            nodes = tuple(surface.effective(node) for node in
                          (*step_nodes(turn.turn_id, decision.step_no, call_ids), *receipts, *answers))
            targets.extend(nodes)
            if read_new and (old is None or decision.step_no > old.through_turn):
                sources.extend(nodes)
        if selected.includes_final:
            answer = HistoryNode(turn_id=turn.turn_id, kind="answer")
            targets.append(surface.effective(answer))
            answer_slots.append(turn.turn_id)
            if read_new:
                sources.append(answer)
    target_set = frozenset(targets)
    return _SummarySelection(tuple(node for node in surface.order if node in target_set),
                             tuple(dict.fromkeys(sources)), tuple(answer_slots))


def summary_activation(
    owner: InteractionTrace, surface: HistoryFold, checkpoint: HistoryCompactionCheckpoint, selection: _SummarySelection,
) -> HistoryActivation:
    tail = checkpoint.sources[-1]
    summary_node = HistoryNode(turn_id=owner.turn_id, kind="summary", created_revision=owner.revision + 1)
    layout = HistorySummaryLayout(node=summary_node, targets=selection.targets,
        sources=selection.inputs, checkpoint=checkpoint, answer_slots=selection.answer_slots,
        partial_turn=None if tail.includes_final else tail.run_ref)
    return HistoryActivation(predecessor=surface.digest, revision=owner.revision + 1, summary=layout)
