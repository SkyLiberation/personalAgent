"""Record and recover logical model calls and their wire originals."""
from hashlib import sha256
from typing import Protocol
from uuid import uuid4

from personal_agent.application.bash_execution.models import canonical_digest
from personal_agent.capabilities.contracts.model import (
    ModelInvocationContinuation, ModelInvocationUnavailable, ModelResponseRecord, StructuredModelRequest,
    StructuredModelResponse,
)
from personal_agent.kernel.contracts.scope import ExecutionScope

from .errors import ConversationOperationConflict, ConversationOperationNotFound
from .models import (
    InteractionTrace, ModelDecisionRecord, ModelRequestReference, ModelResponseReference, StoredModelRequest,
)
from .ports import ConversationRevisionStore


class ModelInvocationOriginals(Protocol):
    def write_request(self, run_ref: str, invocation_id: str, text: str) -> None: ...

    def read_request(self, run_ref: str, invocation_id: str) -> str: ...

    def write_response(self, run_ref: str, invocation_id: str, sequence: int, text: str) -> None: ...

    def read_responses(self, run_ref: str, invocation_id: str) -> tuple[ModelResponseRecord, ...]: ...


class InMemoryModelInvocationOriginals:
    def __init__(self) -> None:
        self._model_request_originals: dict[tuple[str, str], str] = {}
        self._model_response_originals: dict[tuple[str, str], list[str]] = {}

    def write_request(self, run_ref: str, invocation_id: str, text: str) -> None:
        key = (run_ref, invocation_id)
        existing = self._model_request_originals.get(key)
        if existing is not None and existing != text:
            raise ConversationOperationConflict("模型原请求不可改写")
        self._model_request_originals[key] = text

    def read_request(self, run_ref: str, invocation_id: str) -> str:
        return self._model_request_originals[(run_ref, invocation_id)]

    def write_response(self, run_ref: str, invocation_id: str, sequence: int, text: str) -> None:
        originals = self._model_response_originals.setdefault((run_ref, invocation_id), [])
        if sequence < len(originals):
            if originals[sequence] != text:
                raise ConversationOperationConflict("模型响应序号原件冲突")
        elif sequence == len(originals):
            originals.append(text)
        else:
            raise ConversationOperationConflict("模型响应原件序号不连续")

    def read_responses(self, run_ref: str, invocation_id: str) -> tuple[ModelResponseRecord, ...]:
        return tuple(ModelResponseRecord.model_validate_json(text)
            for text in self._model_response_originals.get((run_ref, invocation_id), ()))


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
            if record.consumed:
                continue
            for original in self._originals.read_responses(scope.turn_id, record.invocation_id):
                self.record_model_response(scope, original)
        return self._journal.get(scope.turn_id)

    def begin_model_invocation(
        self, scope: ExecutionScope, request: StructuredModelRequest,
    ) -> tuple[StructuredModelRequest, ModelInvocationContinuation]:
        """Persist original request and stable identity before any paid send."""
        with self._journal.exclusive_run(scope.turn_id):
            return self._begin_model_invocation(scope, request)

    def _begin_model_invocation(
        self, scope: ExecutionScope, request: StructuredModelRequest,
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
            for observed in self._originals.read_responses(scope.turn_id, pending.invocation_id):
                self.record_model_response(scope, observed)
            pending = next(record for record in self._journal.get(scope.turn_id).model_decisions
                           if record.invocation_id == pending.invocation_id)
            original = self.model_request(scope.turn_id, pending).restore(request.output_type)
            return original, ModelInvocationContinuation.for_request(original,
                invocation_id=pending.invocation_id, response_records=self.model_response_records(scope.turn_id, pending))
        invocation_id = uuid4().hex
        stored = StoredModelRequest.from_request(request)
        text = stored.model_dump_json()
        self._originals.write_request(scope.turn_id, invocation_id, text)
        reference = ModelRequestReference(invocation_id=invocation_id, operation=request.operation,
            request_digest=stored.request_digest, content_digest=sha256(text.encode("utf-8")).hexdigest(),
            context_projection_ref=stored.context_projection_ref, consumer_key=stored.consumer_key,
            output_type_name=stored.output_type_name,
            output_schema_digest=canonical_digest(stored.output_schema) if stored.output_schema is not None else None, max_output_repairs=stored.max_output_repairs,
            kind=stored.kind)
        step_no = None
        if request.kind == "tool_calling":
            step_no = next((record.step_no for record in reversed(trace.model_decisions)
                            if record.step_no is not None), 0) + 1
        record = ModelDecisionRecord(invocation_id=invocation_id, operation=request.operation,
            request=reference, input_start=len(trace.inputs), step_no=step_no)
        self._journal.update(scope, lambda current: current.model_copy(update={"revision": current.revision + 1,
            "model_decisions": (*current.model_decisions, record)}))
        return request, ModelInvocationContinuation.for_request(request, invocation_id=invocation_id)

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
            existing_ref = next((item for record in records for item in record.response_refs
                                 if item.attempt_id == response.attempt_id), None)
            if existing_ref is not None and existing_ref.invocation_id != response.invocation_id:
                raise ConversationOperationConflict("模型attempt身份已属于另一调用")
            existing = self._originals.read_responses(scope.turn_id, response.invocation_id)[existing_ref.sequence] if existing_ref is not None else None
            if existing is not None:
                if existing != response:
                    raise ConversationOperationConflict("同一模型attempt原件不可改写")
                return trace
            sequence = len(invocation.response_refs)
            text = response.model_dump_json()
            self._originals.write_response(scope.turn_id, response.invocation_id, sequence, text)
            reference = ModelResponseReference(invocation_id=response.invocation_id, attempt_id=response.attempt_id,
                sequence=sequence, content_digest=sha256(text.encode("utf-8")).hexdigest())
            records[index] = invocation.model_copy(update={"response_refs": (*invocation.response_refs, reference)})
            usage = trace.usage
            complete = (usage.provider_usage_complete and response.input_tokens is not None
                        and response.output_tokens is not None and usage.model_calls is not None
                        and usage.input_tokens is not None and usage.output_tokens is not None)
            total = response.total_tokens
            if total is None:
                total = (response.input_tokens or 0) + (response.output_tokens or 0)
            usage = usage.model_copy(update={"provider_usage_complete": complete,
                "model_calls": usage.model_calls + 1 if complete else None,
                "input_tokens": usage.input_tokens + response.input_tokens if complete else None,
                "output_tokens": usage.output_tokens + response.output_tokens if complete else None,
                "total_tokens": usage.total_tokens + total})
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
            records[index] = previous.model_copy(update={
                "assistant": response.assistant_message if response is not None else previous.assistant,
                "protocol_exchanges": response.protocol_exchanges if response is not None else previous.protocol_exchanges,
                "status": "decoded" if failure is None else "invalid" if previous.response_refs else "failed",
                "diagnostics": str(failure)[:2000] if failure is not None else None,
                "consumed": failure is not None and not previous.response_refs and not recoverable_transport})
            return trace.model_copy(update={"revision": trace.revision + 1, "model_decisions": tuple(records)})
        return self._journal.update(scope, finish)

    def model_request(self, run_ref: str, record: ModelDecisionRecord) -> StoredModelRequest:
        text = self._originals.read_request(run_ref, record.invocation_id)
        if sha256(text.encode("utf-8")).hexdigest() != record.request.content_digest:
            raise ConversationOperationConflict("模型原请求引用摘要不匹配")
        stored = StoredModelRequest.model_validate_json(text)
        if (stored.request_digest != record.request.request_digest or stored.operation != record.operation
                or stored.consumer_key != record.request.consumer_key
                or (canonical_digest(stored.output_schema) if stored.output_schema is not None else None) != record.request.output_schema_digest):
            raise ConversationOperationConflict("模型原请求绑定不匹配")
        return stored

    def model_response_records(self, run_ref: str, record: ModelDecisionRecord) -> tuple[ModelResponseRecord, ...]:
        originals = self._originals.read_responses(run_ref, record.invocation_id)
        if len(originals) < len(record.response_refs):
            raise ConversationOperationConflict("已提交模型响应原件缺失")
        result = []
        for index, reference in enumerate(record.response_refs):
            original = originals[index]
            text = original.model_dump_json()
            if (reference.sequence != index or reference.invocation_id != record.invocation_id
                    or original.attempt_id != reference.attempt_id
                    or sha256(text.encode("utf-8")).hexdigest() != reference.content_digest):
                raise ConversationOperationConflict("模型响应原件引用或序号不匹配")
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
