"""Record and recover logical model calls and their wire originals."""
from hashlib import sha256
from functools import partial
from time import sleep
from typing import TYPE_CHECKING, Callable, Protocol, TypeVar
from uuid import uuid4

from personal_agent.application.bash_execution.models import canonical_digest
from personal_agent.capabilities.contracts.model import (
    ModelAttemptRecord, ModelInvocationContinuation, ModelInvocationRecorder, ModelInvocationUnavailable, ModelResponseRecord, ModelSelectionUnavailable, StructuredModelRequest,
    StructuredModelResponse,
)
from personal_agent.capabilities.model_resolution import ModelInvocationDenied
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.timing import ProcessInstant

from .errors import ConversationOperationConflict, ConversationOperationNotFound, ConversationOriginalMissing, ConversationWriterBusy
from .history_models import InvocationHistoryBinding
from .models import (
    InteractionTrace, ModelDecisionRecord, ModelRequestReference, ModelResponseReference, StoredModelRequest,
    TurnContextComposition,
)
from .ports import ConversationRevisionStore

if TYPE_CHECKING:
    from .deferred_runtime import DeferredStep

_Fact = TypeVar("_Fact", ModelAttemptRecord, ModelResponseRecord)


def _commit_when_available(callback: Callable[[_Fact], InteractionTrace], fact: _Fact) -> None:
    # A detached worker can reconcile after the active Turn writer releases its lock.
    while True:
        try:
            callback(fact)
            return
        except ConversationWriterBusy:
            sleep(0.05)


class ModelInvocationOriginals(Protocol):
    def write_request(self, run_ref: str, invocation_id: str, text: str) -> None: ...

    def read_request(self, run_ref: str, invocation_id: str) -> str: ...

    def write_response(self, run_ref: str, invocation_id: str, attempt_id: str, text: str) -> None: ...

    def read_response(self, run_ref: str, invocation_id: str, attempt_id: str) -> str | None: ...


def read_model_response(originals: ModelInvocationOriginals, run_ref: str,
                        reference: ModelResponseReference) -> ModelResponseRecord:
    text = originals.read_response(run_ref, reference.invocation_id, reference.attempt_id)
    if text is None:
        raise ConversationOriginalMissing("已提交模型响应原件缺失")
    if sha256(text.encode("utf-8")).hexdigest() != reference.content_digest:
        raise ConversationOperationConflict("模型响应原件引用摘要不匹配")
    record = ModelResponseRecord.model_validate_json(text)
    if record.invocation_id != reference.invocation_id or record.attempt_id != reference.attempt_id:
        raise ConversationOperationConflict("模型响应原件身份不匹配")
    return record


def read_model_request(originals: ModelInvocationOriginals, run_ref: str,
                       record: ModelDecisionRecord) -> StoredModelRequest:
    text = originals.read_request(run_ref, record.invocation_id)
    if sha256(text.encode("utf-8")).hexdigest() != record.request.content_digest:
        raise ConversationOperationConflict("模型原请求引用摘要不匹配")
    stored = StoredModelRequest.model_validate_json(text)
    if (stored.request_digest != record.request.request_digest or stored.operation != record.operation
            or stored.consumer_key != record.request.consumer_key
            or stored.context_projection_ref != record.request.context_projection_ref
            or (canonical_digest(stored.output_schema) if stored.output_schema is not None else None)
            != record.request.output_schema_digest):
        raise ConversationOperationConflict("模型原请求绑定不匹配")
    return stored


class InMemoryModelInvocationOriginals:
    def __init__(self) -> None:
        self._model_request_originals: dict[tuple[str, str], str] = {}
        self._model_response_originals: dict[tuple[str, str, str], str] = {}

    def write_request(self, run_ref: str, invocation_id: str, text: str) -> None:
        self._model_request_originals[(run_ref, invocation_id)] = text

    def read_request(self, run_ref: str, invocation_id: str) -> str:
        return self._model_request_originals[(run_ref, invocation_id)]

    def write_response(self, run_ref: str, invocation_id: str, attempt_id: str, text: str) -> None:
        if self._model_response_originals.setdefault((run_ref, invocation_id, attempt_id), text) != text:
            raise ConversationOperationConflict("模型尝试原件不可改写")

    def read_response(self, run_ref: str, invocation_id: str, attempt_id: str) -> str | None:
        return self._model_response_originals.get((run_ref, invocation_id, attempt_id))


class ConversationModelInvocations:
    def __init__(self, journal: ConversationRevisionStore, originals: ModelInvocationOriginals) -> None:
        self._journal = journal
        self._originals = originals

    def recover_model_response_originals(self, scope: ExecutionScope) -> InteractionTrace:
        """Account complete orphan tail originals before admission of new work."""
        trace = self._journal.get(scope.turn_id)
        if trace is None:
            raise ConversationOperationNotFound("interaction run not found")
        if trace.principal != scope.principal or trace.session_id != scope.session_id:
            raise PermissionError("interaction journal scope mismatch")
        for record in trace.model_decisions:
            self._recover_responses(scope, record)
        return self._journal.get(scope.turn_id)

    def _recover_responses(self, scope: ExecutionScope, record: ModelDecisionRecord) -> None:
        for attempt in record.attempts:
            if attempt.decode_status is not None or attempt.transport_error is not None:
                continue
            text = self._originals.read_response(scope.turn_id, record.invocation_id, attempt.attempt_id)
            if text is None and attempt.original_write_failed:
                raise ConversationOriginalMissing("模型已返回完整响应，但原件写入失败")
            if text is not None:
                original = ModelResponseRecord.model_validate_json(text)
                if (original.invocation_id, original.attempt_id) != (record.invocation_id, attempt.attempt_id):
                    raise ConversationOperationConflict("孤立模型响应原件身份不匹配")
                _commit_when_available(partial(self.record_model_response, scope), original)

    def begin_model_invocation(
        self, scope: ExecutionScope, request: StructuredModelRequest, *, deferred: "DeferredStep | None" = None,
        history: InvocationHistoryBinding | None = None,
        composition: TurnContextComposition | None = None,
    ) -> tuple[StructuredModelRequest, ModelInvocationContinuation]:
        """Persist original request and stable identity before any paid send."""
        with self._journal.exclusive_run(scope.turn_id):
            return self._begin_model_invocation(scope, request, deferred=deferred, history=history, composition=composition)

    def _begin_model_invocation(
        self, scope: ExecutionScope, request: StructuredModelRequest, *, deferred: "DeferredStep | None" = None,
        history: InvocationHistoryBinding | None = None,
        composition: TurnContextComposition | None = None,
    ) -> tuple[StructuredModelRequest, ModelInvocationContinuation]:
        trace = self._journal.get(scope.turn_id)
        if trace is None:
            raise ConversationOperationNotFound("interaction run not found")
        if trace.principal != scope.principal or trace.session_id != scope.session_id:
            raise PermissionError("interaction journal scope mismatch")
        pending = next((record for record in reversed(trace.model_decisions)
                        if not record.consumed and record.operation == request.operation
                        and record.request.consumer_key == request.consumer_key), None)
        if pending is not None:
            stored = self.model_request(scope.turn_id, pending)
            if (request.kind != stored.kind or request.max_output_repairs != stored.max_output_repairs
                    or request.output_transport != stored.output_transport or request.response_format != stored.response_format):
                raise ConversationOperationConflict("未消费模型调用的当前输出策略或修复额度已变化")
            # Recover complete sequenced originals written before a crashed Trace commit.
            self._recover_responses(scope, pending)
            pending = next(record for record in self._journal.get(scope.turn_id).model_decisions
                           if record.invocation_id == pending.invocation_id)
            original = self.model_request(scope.turn_id, pending).restore(request.output_type)
            return original, ModelInvocationContinuation.for_request(original,
                invocation_id=pending.invocation_id, response_records=self.model_response_records(scope.turn_id, pending),
                attempts=pending.attempts)
        step = trace.preparing_model_step if request.operation == "agent_interaction_turn" else None
        if request.operation == "agent_interaction_turn" and (step is None or history is None or composition is None):
            raise ConversationOperationConflict("主模型调用缺少已固定的步骤、历史或上下文组成")
        invocation_id = step.invocation_id if step is not None else uuid4().hex
        stored = StoredModelRequest.from_request(request)
        text = stored.model_dump_json()
        # The exclusive run writer has checked for an already registered invocation.
        # A crash may have left only an unregistered request file in this slot.
        self._originals.write_request(scope.turn_id, invocation_id, text)
        reference = ModelRequestReference(invocation_id=invocation_id, operation=request.operation,
            request_digest=stored.request_digest, content_digest=sha256(text.encode("utf-8")).hexdigest(),
            context_projection_ref=stored.context_projection_ref, consumer_key=stored.consumer_key,
            output_type_name=stored.output_type_name,
            output_schema_digest=canonical_digest(stored.output_schema) if stored.output_schema is not None else None, max_output_repairs=stored.max_output_repairs,
            kind=stored.kind)
        added_inputs = deferred.inputs if deferred is not None else ()
        if history is not None:
            if (not history.position or history.position[-1].turn_id != scope.turn_id
                    or history.position[-1].revision != trace.revision):
                raise ConversationOperationConflict("模型请求历史位置已变化")
            # The same registration also commits any deferred observations in the request.
            registered = history.position[-1].model_copy(update={"revision": trace.revision + 1})
            history = history.model_copy(update={"position": (*history.position[:-1], registered)})
        record = ModelDecisionRecord(invocation_id=invocation_id, operation=request.operation,
            request=reference, history=history, prepared_composition=composition,
            input_start=len(trace.inputs) + len(added_inputs), step_no=step.step_no if step is not None else None,
            step_started_at=step.started_at if step is not None else None,
            step_binding=step.binding if step is not None else None)
        read_model_request(self._originals, scope.turn_id, record)

        def register(current: InteractionTrace) -> InteractionTrace:
            if history is not None and current.revision != trace.revision:
                raise ConversationOperationConflict("模型调用登记前历史位置已变化")
            return current.model_copy(update={"revision": current.revision + 1,
                "inputs": (*current.inputs, *added_inputs), "model_decisions": (*current.model_decisions, record),
                "preparing_model_step": None if step is not None else current.preparing_model_step})

        if deferred is None:
            self._journal.update(scope, register)
        else:
            self._journal.claim_for_step(scope, deferred.parent, deferred.notices, register)
        return request, ModelInvocationContinuation.for_request(request, invocation_id=invocation_id)

    def recorder(self, scope: ExecutionScope, invocation_id: str) -> ModelInvocationRecorder:
        def archive(response: ModelResponseRecord) -> None:
            if response.invocation_id != invocation_id:
                raise ConversationOperationConflict("模型响应不属于当前调用")
            self._originals.write_response(scope.turn_id, invocation_id, response.attempt_id, response.model_dump_json())

        return ModelInvocationRecorder(archive=archive,
            receive=partial(_commit_when_available, partial(self.record_model_response, scope)),
            observe=partial(_commit_when_available, partial(self.record_model_attempt, scope, invocation_id)))

    @staticmethod
    def _attempts_with(invocation: ModelDecisionRecord, observation: ModelAttemptRecord) -> tuple[ModelAttemptRecord, ...]:
        attempts = list(invocation.attempts)
        for index, previous in enumerate(attempts):
            if previous.attempt_id == observation.attempt_id:
                try:
                    attempts[index] = previous.observe(observation)
                except ValueError as error:
                    raise ConversationOperationConflict("同一模型尝试的结算冲突") from error
                return tuple(attempts)
        raise ConversationOperationConflict("模型尝试缺少派发前登记")

    def record_model_attempt(self, scope: ExecutionScope, invocation_id: str,
                             observation: ModelAttemptRecord) -> InteractionTrace:
        def append(trace: InteractionTrace) -> InteractionTrace:
            records = list(trace.model_decisions)
            for index, invocation in enumerate(records):
                if invocation.invocation_id != invocation_id:
                    continue
                if any(attempt.attempt_id == observation.attempt_id for attempt in invocation.attempts):
                    attempts = self._attempts_with(invocation, observation)
                else:
                    registration = ModelAttemptRecord(attempt_id=observation.attempt_id, capacity=observation.capacity,
                                                      route=observation.route)
                    if invocation.consumed or registration != observation:
                        raise ConversationOperationConflict("模型尝试缺少派发前登记")
                    if any(a.attempt_id == observation.attempt_id for r in records for a in r.attempts):
                        raise ConversationOperationConflict("模型尝试已属于另一调用")
                    selected = invocation.step_binding.selection if invocation.step_binding is not None else None
                    route = observation.route
                    if selected is not None and (route is None or
                            (route.route_id, route.model_id, route.explicit_effort, route.transport_id)
                            != (selected.route_id, selected.model_id, selected.explicit_effort,
                                invocation.step_binding.transport_id)):
                        raise ConversationOperationConflict("模型尝试与当前步骤的固定选择不一致")
                    attempts = (*invocation.attempts, observation)
                if attempts == invocation.attempts:
                    return trace
                records[index] = invocation.model_copy(update={"attempts": attempts})
                return trace.model_copy(update={"revision": trace.revision + 1, "model_decisions": tuple(records)})
            raise ConversationOperationConflict("模型尝试缺少已存调用")
        return self._journal.update(scope, append)

    def record_model_response(self, scope: ExecutionScope, response: ModelResponseRecord) -> InteractionTrace:
        """Commit each actual attempt once, before the Adapter decodes it."""
        def append(trace: InteractionTrace) -> InteractionTrace:
            records = list(trace.model_decisions)
            index = next((i for i, item in enumerate(records) if item.invocation_id == response.invocation_id), None)
            if index is None:
                raise ConversationOperationConflict("模型原响应缺少已存调用绑定")
            invocation = records[index]
            if (response.operation != invocation.operation or response.request_digest != invocation.request.request_digest
                    or response.context_projection_ref != invocation.request.context_projection_ref):
                raise ConversationOperationConflict("模型原响应绑定与已存原请求不一致")
            attempt = next((item for item in invocation.attempts if item.attempt_id == response.attempt_id), None)
            if attempt is None:
                raise ConversationOperationConflict("模型原响应缺少已登记的尝试")
            if attempt.route is not None and (response.transport_id, response.requested_model) != (
                    attempt.route.transport_id, attempt.route.model_id):
                raise ConversationOperationConflict("模型原响应与已登记的派发目标不一致")
            text = response.model_dump_json()
            digest = sha256(text.encode("utf-8")).hexdigest()
            existing = next((ref for ref in invocation.response_refs if ref.attempt_id == response.attempt_id), None)
            if existing is not None:
                if existing.content_digest != digest:
                    raise ConversationOperationConflict("同一模型attempt原件不可改写")
                return trace
            reference = ModelResponseReference(invocation_id=response.invocation_id, attempt_id=response.attempt_id,
                sequence=len(invocation.response_refs), content_digest=digest)
            if self._originals.read_response(scope.turn_id, response.invocation_id, response.attempt_id) != text:
                raise ConversationOperationConflict("模型响应原件未完整保存")
            attempts = self._attempts_with(invocation, ModelAttemptRecord(
                attempt_id=response.attempt_id, dispatched=True, decode_status="pending", elapsed_ms=response.latency_ms,
                first_byte_ms=response.first_byte_ms, first_delta_ms=response.first_delta_ms,
                last_delta_ms=response.last_delta_ms, terminal_frame_ms=response.terminal_frame_ms))
            records[index] = invocation.model_copy(update={"attempts": attempts, "response_refs": (*invocation.response_refs, reference)})
            usage = trace.usage
            sample = response.usage
            complete = (usage.provider_usage_complete and sample.input_tokens is not None
                        and sample.output_tokens is not None and usage.model_calls is not None
                        and usage.input_tokens is not None and usage.output_tokens is not None)
            usage = usage.model_copy(update={"provider_usage_complete": complete,
                "model_calls": usage.model_calls + 1 if complete else None,
                "input_tokens": usage.input_tokens + sample.input_tokens if complete else None,
                "output_tokens": usage.output_tokens + sample.output_tokens if complete else None,
                "total_tokens": usage.total_tokens + sample.known_tokens})
            return trace.model_copy(update={"revision": trace.revision + 1,
                "model_decisions": tuple(records), "usage": usage})
        return self._journal.update(scope, append)

    def finish_model_invocation(
        self, scope: ExecutionScope, invocation_id: str, *, response: StructuredModelResponse | None = None,
        failure: Exception | None = None,
    ) -> InteractionTrace:
        def finish(trace: InteractionTrace) -> InteractionTrace:
            records = list(trace.model_decisions)
            index = next(i for i, item in enumerate(records) if item.invocation_id == invocation_id)
            previous = records[index]
            if response is not None:
                originals = self.model_response_records(scope.turn_id, previous)
                if tuple(response.response_records) != originals:
                    raise ConversationOperationConflict("解码结果未绑定当前完整响应原件序列")
            recoverable_transport = (previous.step_no is not None
                and isinstance(failure, ModelInvocationUnavailable) and failure.retryable)
            assistant = response.assistant_message if response is not None else previous.assistant
            assembled_at = previous.assistant_assembled_at
            if previous.step_no is not None and previous.assistant is None and assistant is not None:
                assembled_at = ProcessInstant.now()
            records[index] = previous.model_copy(update={
                "assistant": assistant, "assistant_assembled_at": assembled_at,
                "protocol_exchanges": response.protocol_exchanges if response is not None else previous.protocol_exchanges,
                "status": "decoded" if failure is None else "invalid" if previous.active_response_refs else "failed",
                "diagnostics": str(failure)[:2000] if failure is not None else None})
            if isinstance(failure, (ModelSelectionUnavailable, ModelInvocationDenied)) or (
                failure is not None and not previous.active_response_refs and not recoverable_transport
            ):
                records[index] = records[index].consume()
            return trace.model_copy(update={"revision": trace.revision + 1, "model_decisions": tuple(records)})
        return self._journal.update(scope, finish)

    def model_request(self, run_ref: str, record: ModelDecisionRecord) -> StoredModelRequest:
        return read_model_request(self._originals, run_ref, record)

    def model_response_records(self, run_ref: str, record: ModelDecisionRecord) -> tuple[ModelResponseRecord, ...]:
        result = []
        for reference in record.active_response_refs:
            original = read_model_response(self._originals, run_ref, reference)
            if (original.invocation_id != record.invocation_id or original.operation != record.operation
                    or original.request_digest != record.request.request_digest
                    or original.context_projection_ref != record.request.context_projection_ref):
                raise ConversationOperationConflict("模型响应原件请求绑定不匹配")
            result.append(original)
        if record.assistant is not None and result:
            allowed = (result[-1],) if record.consumed else result
            if not any(record.assistant == original.assistant_message for original in allowed):
                raise ConversationOperationConflict("模型assistant投影与响应原件不一致")
        return tuple(result)
