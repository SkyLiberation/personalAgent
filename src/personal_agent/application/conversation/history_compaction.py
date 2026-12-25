"""Conversation-local history selection, immutable export and checkpoint activation."""
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from hashlib import sha256

from pydantic import ValidationError

from personal_agent.application.artifacts.models import artifact_file_path
from personal_agent.capabilities.contracts.model import (
    ModelAssistantMessage, ModelCapacityCheck, ModelCapacityRefused, ModelInvocationUnavailable, StructuredModelRequest,
    StructuredModelResponse, StructuredOutputFailure, sealed_context_projection_ref,
)
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import ExecutionScope

from personal_agent.plugins.core.session.surface import SessionSurface, step_nodes
from personal_agent.plugins.core.session_store.surface import replay_surface

from .analysis_tasks import task_traces
from .artifact_sources import input_resource_refs, tool_result_artifact_refs
from .context_materialization import FILE_READ_CAPABILITIES, READ_FILE_CAPABILITY, file_read_actions
from .errors import ConversationFailure, ConversationOperationConflict
from .file_search import GrepFileArguments
from .history_compaction_source import (
    history_digest, main_decisions, render_history_run, run_source, select_coverage,
    snapshot_json, snapshot_result_positions,
)
from .history_models import (
    HistoryActivation, HistoryBlockBinding, HistoryCompactionCheckpoint, HistoryNode, HistoryRunCoverage,
    HistorySummary, HistorySummaryLayout, InvocationHistoryBinding,
)
from .history_tool_pruning import ToolResultPruner
from .model_history import (
    HistoryProjection,
    LoopHistoryInput,
    decision_input_indices,
    input_identity,
    prior_analysis_turns,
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
from personal_agent.application.conversation.history_text import (
    CONTEXT_HISTORY_DELIVERED_TEXT,
    CONTEXT_HISTORY_PARTIAL_TEXT,
    HISTORY_RESULT_LOCATIONS_TEXT,
    HISTORY_SOURCE_INVALID_TEXT,
)
from personal_agent.kernel.contracts.prompt import PromptSpec

HISTORY_COMPACTION_DIRECT_TEXT = PromptSpec('conversation.history_compaction.direct', 'v1-en.1', """## History summary requirements

Merge the prior summary and newly covered history in interaction order. Record applicable user requirements and changes, actual actions and results, repairs, deliveries, and unresolved issues. Preserve exact values, sources, paths for recovering originals, and applicable plan steps and their status. Follow later evidence when a result has been repaired or replaced. Use Runtime facts for permission and delivery status. Return only `HistorySummary.working_summary` in Markdown.""")

CONTEXT_HISTORY_INPUT_TEXT = """## Current turn input

{question}

Current run status
{delivery}

Snapshot file_path is `{snapshot_id}`.

## Newly covered history

{history}"""

HISTORY_SOURCE_CHANGED_TEXT = (
    'The history or checkpoint changed during summarization; usage is retained and the new state '
    'is not overwritten.'
)

CONTEXT_HISTORY_SNAPSHOT_TEXT = (
    '- Read history snapshot `{file_path}` with {readers}, passing it as file_path. In the '
    'snapshot, find results_and_feedback by run_ref (run ID) and decision_turn (decision '
    "number). Each tool receipt's payload contains the tool output returned at the time."
)

HISTORY_NO_CLOSED_PROGRESS_TEXT = 'There is no newly closed history to compact; repeated compaction without progress has stopped.'

HISTORY_EXPORT_INCOMPLETE_TEXT = 'The original history export is incomplete; the original history must remain in the input.'

HISTORY_SUMMARY_INCOMPLETE_TEXT = 'The history summary is empty or truncated and was not activated.'

CONTEXT_HISTORY_INLINE_READ_TEXT = (
    '{source} Read this receipt from the history snapshot with `{reader}`, passing '
    '`file_path={file_path}`, `start_line={line}`, and `start_column={column}`.{arguments}'
)

CONTEXT_HISTORY_INLINE_SEARCH_TEXT = (
    '{source} Find this receipt in the history snapshot with `{reader}`, passing '
    '`file_path={file_path}` and `keyword={keyword}`.{arguments}'
)

CONTEXT_HISTORY_ARTIFACT_TEXT = (
    '- Run `{run_ref}`, decision {turn}, `{source_tool}` call `{action_id}`. Pass `{file_path}` '
    'as file_path to {readers}.{arguments}'
)


# Keep source descriptions small even when a call includes a document body.
_MAX_SOURCE_ARGUMENT_CHARS = 512
_DEFAULT_COMPACTION_HEADROOM = 65_536


def history_pressure_limit(capacity: ModelCapacityCheck) -> int:
    message_budget = capacity.context_window_tokens - capacity.output_reserve_tokens
    threshold = min(capacity.context_window_tokens * 4 // 5, message_budget - _DEFAULT_COMPACTION_HEADROOM)
    if threshold <= 0 or message_budget * 16 // 100 >= threshold:
        raise ModelCapacityRefused(capacity.operation, "capacity_profile_mismatch")
    return threshold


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
    record_usage: RecordContextUsage, pruner: ToolResultPruner | None,
) -> ConversationContextHooks:
    plugin = HistoryCompactor(journal=journal, artifacts=artifacts, generate=generate,
        record_usage=record_usage, pruner=pruner)
    return ConversationContextHooks(
        plugins=(plugin,),
        project_summary=plugin.project_summary,
        validate_history_resource=plugin.validate_history_resource,
    )


class HistoryCompactor:
    """The journal owns facts and usage; this collaborator owns only their input view."""

    def __init__(self, *, journal: ConversationRevisionStore,
                 artifacts: InteractionArtifactPort,
                 generate: GenerateContextModel,
                 record_usage: RecordContextUsage,
                 pruner: ToolResultPruner | None) -> None:
        self.pruner = pruner
        self.journal, self.artifacts = journal, artifacts
        self.generate, self.record_usage = generate, record_usage

    def _prune_tool_results(self, current: LoopDecisionProjection) -> bool:
        if self.pruner is None:
            return False
        owner = current.sources[-1]
        revision = owner.revision + 1
        edits = self.pruner.propose(current.tool_results, revision=revision)
        if not edits:
            return False
        activation = HistoryActivation(
            predecessor=current.history.activation_digest, revision=revision, pruning=edits,
        )
        self._activate(owner, current.sources, activation)
        return True

    @hookimpl(trylast=True)
    def prepare_decision(self, event: RequestPreparation) -> LoopDecisionProjection:
        run_ref, build, refresh, measure = event.turn_id, event.build, event.refresh, event.measure
        for attempt in range(3):
            current = build()
            capacity, refusal = self._measure_candidate(current, measure)
            if capacity is None:
                return current.with_capacity(None)
            pressure = history_input_pressure(capacity, current.sources)
            if attempt == 0 and pressure >= history_pressure_limit(capacity) and self._prune_tool_results(current):
                current = build()
                capacity, refusal = self._measure_candidate(current, measure)
                if capacity is None:
                    return current.with_capacity(None)
                pressure = history_input_pressure(capacity, current.sources)
            if (pressure >= history_pressure_limit(capacity)
                    and attempt < 2 and self.has_safe_prefix(run_ref)):
                baseline = capacity.estimated_input_tokens

                def verify_reduction(candidate: HistoryActivation) -> None:
                    reduced, _ = self._measure_candidate(build(preview=candidate, refresh_inputs=True), measure)
                    if reduced is None or reduced.estimated_input_tokens >= baseline:
                        raise ValueError(HISTORY_SUMMARY_INCOMPLETE_TEXT)

                try:
                    self.compact(run_ref, verify_reduction=verify_reduction)
                except ModelCapacityRefused:
                    raise
                except (ValueError, OSError, ConversationOperationConflict) as failure:
                    raise ConversationFailure('The history summary was not activated: {failure}'.format(failure=failure),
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
        if self._prune_tool_results(current):
            current = build()
        if not self.has_safe_prefix(run_ref):
            return reduced(current)

        def verify_reduction(activation: HistoryActivation) -> None:
            if reduced(build(preview=activation, refresh_inputs=True)) is None:
                raise ValueError(HISTORY_SUMMARY_INCOMPLETE_TEXT)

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

    def validate_history_resource(self, trace: InteractionTrace, ref: ResourceRef) -> None:
        checkpoint = replay_surface(self._sources(trace)).checkpoint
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
                raise ConversationOperationConflict('The Journal revision conflicted while activating the history summary.')
            replay_surface((*branch[:-1], current), candidate=edit)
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
        checkpoint = candidate or replay_surface(sources).checkpoint
        if checkpoint is None:
            return None
        by_run = {source.turn_id: source for source in sources}
        if (checkpoint.run_ref not in by_run or checkpoint.snapshot_ref.owner != trace.principal
                or checkpoint.source_revision > by_run[checkpoint.run_ref].revision):
            raise ConversationOperationConflict(HISTORY_SOURCE_INVALID_TEXT)
        if len({item.run_ref for item in checkpoint.sources}) != len(checkpoint.sources):
            raise ConversationOperationConflict('The history summary covers invalid or duplicate items.')
        exported = []
        for item in checkpoint.sources:
            source = by_run.get(item.run_ref)
            if source is None or not any(record.step_no == item.through_turn for record in main_decisions(source)):
                raise ConversationOperationConflict('The history summary references a model decision that does not exist.')
            if item.includes_final and source.final_message is None:
                raise ConversationOperationConflict(HISTORY_SOURCE_INVALID_TEXT)
            content = run_source(source, item.through_turn, item.includes_final)
            if history_digest(content) != item.source_digest:
                raise ConversationOperationConflict(HISTORY_SOURCE_CHANGED_TEXT)
            exported.append(content)
        if history_digest(exported) != checkpoint.source_digest:
            raise ConversationOperationConflict(HISTORY_SOURCE_CHANGED_TEXT)
        snapshot = self.artifacts.read_snapshot(checkpoint.snapshot_ref,
            principal=trace.principal, owner=trace.principal)
        if (sha256(snapshot.content.encode("utf-8")).hexdigest() != checkpoint.snapshot_digest
                or snapshot.content_digest != checkpoint.snapshot_digest
                or json.loads(snapshot.content) != exported):
            raise ConversationOperationConflict('The history snapshot content digest does not match.')
        return _ValidatedHistory(checkpoint, exported, snapshot.content)

    def project_summary(self, context: LoopHistoryInput) -> HistoryProjection:
        trace, surface = context.trace, context.surface
        visible, actions = context.observations, context.actions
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
            argument_context = ('\n  Original arguments identifying the source {arguments}'.format(arguments=arguments)
                                if arguments is not None else "")
            source = dict(run_ref=run_ref, turn=record.step_no, action_id=observation.action_id,
                          source_tool=observation.capability_id)
            if snapshot_readers:
                for ref in (*refs, *outputs):
                    artifact_sources.append(CONTEXT_HISTORY_ARTIFACT_TEXT.format(
                        **source, file_path=artifact_file_path(ref),
                        readers=", ".join(reader.name for reader in snapshot_readers), arguments=argument_context))
            if refs or position is None or observation.capability_id in FILE_READ_CAPABILITIES:
                continue
            label = '- Run `{run_ref}`, decision {turn}, `{source_tool}` call `{action_id}`.'.format(**source)
            if snapshot_reader is not None:
                artifact_sources.append(CONTEXT_HISTORY_INLINE_READ_TEXT.format(
                    source=label, file_path=snapshot_path, reader=snapshot_reader.name,
                    line=position.line, column=position.column, arguments=argument_context))
                continue
            keyword = _snapshot_search_keyword(validated.content, snapshot_path, observation)
            if keyword is not None:
                artifact_sources.append(CONTEXT_HISTORY_INLINE_SEARCH_TEXT.format(
                    source=label, file_path=snapshot_path, reader=snapshot_readers[0].name,
                    keyword=keyword, arguments=argument_context))

        if snapshot_readers:
            artifact_sources.append(CONTEXT_HISTORY_SNAPSHOT_TEXT.format(
                file_path=snapshot_path, readers=", ".join(reader.name for reader in snapshot_readers)))
        recovery = (HISTORY_RESULT_LOCATIONS_TEXT.render(locations="\n".join(artifact_sources))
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
            raise ValueError(HISTORY_NO_CLOSED_PROGRESS_TEXT)
        old = {item.run_ref: item for item in previous.sources} if previous else {}
        by_run = {source.turn_id: source for source in sources}
        surface = replay_surface(sources)
        exported = [run_source(by_run[item.run_ref], item.through_turn, item.includes_final) for item in coverage]
        new_history = "\n\n".join(render_history_run(by_run[item.run_ref], item,
            after_turn=old[item.run_ref].through_turn if item.run_ref in old else 0,
            pruned=surface.pruned)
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
            limitations=('Original run history, not external evidence.',))
        snapshot = self.artifacts.read_snapshot(snapshot_ref, principal=trace.principal, owner=trace.principal)
        if snapshot.content != text or snapshot.content_digest != content_digest:
            raise ConversationOperationConflict(HISTORY_EXPORT_INCOMPLETE_TEXT)
        prompt = HISTORY_COMPACTION_DIRECT_TEXT
        delivery = (CONTEXT_HISTORY_DELIVERED_TEXT if trace.final_message is not None else CONTEXT_HISTORY_PARTIAL_TEXT)
        contents = CONTEXT_HISTORY_INPUT_TEXT.format(
            question=trace.messages[-1].model_dump_json(),
            delivery=delivery, history=new_history, snapshot_id=artifact_file_path(snapshot_ref))
        if previous is not None:
            contents = '## Previous working summary\n\n{summary}'.format(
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
            position=surface.position,
            activation_digest=surface.activation_digest,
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
            raise ValueError(HISTORY_SUMMARY_INCOMPLETE_TEXT)
        if select_coverage(self._sources(paid), previous) != coverage or paid.history_compaction != trace.history_compaction:
            raise ConversationOperationConflict(HISTORY_SOURCE_CHANGED_TEXT)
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
    branch: tuple[InteractionTrace, ...], surface: SessionSurface, selected_coverage: tuple[HistoryRunCoverage, ...],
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
    return _SummarySelection(tuple(node for node in surface.nodes if node in target_set),
                             tuple(dict.fromkeys(sources)), tuple(answer_slots))


def summary_activation(
    owner: InteractionTrace, surface: SessionSurface, checkpoint: HistoryCompactionCheckpoint, selection: _SummarySelection,
) -> HistoryActivation:
    tail = checkpoint.sources[-1]
    summary_node = HistoryNode(turn_id=owner.turn_id, kind="summary", created_revision=owner.revision + 1)
    layout = HistorySummaryLayout(node=summary_node, targets=selection.targets,
        sources=selection.inputs, checkpoint=checkpoint, answer_slots=selection.answer_slots,
        partial_turn=None if tail.includes_final else tail.run_ref)
    return HistoryActivation(predecessor=surface.activation_digest, revision=owner.revision + 1, summary=layout)
