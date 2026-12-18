"""One logical generation across physical retries, protocol repairs and recorded attempts."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any
from uuid import uuid4

from personal_agent.capabilities.contracts.model import (
    ModelCapacityCheck,
    ModelDelta,
    ModelInvocationContinuation,
    ModelResponseRecord,
    ModelResponseSink,
    StreamUsage,
    StructuredModelRequest,
    StructuredModelResponse,
    StructuredOutputT,
)
from personal_agent.capabilities.contracts.model_failure import RequestRecovery
from personal_agent.infra.model_providers import (
    AdapterBinding,
    ModelSend,
    ModelTransport,
)

from .chat_protocol import ChatProtocol
from .dispatch import ModelDispatch
from .sdk import OpenAIModelClient


def _connect(binding: AdapterBinding) -> ModelTransport:
    factory = binding.adapter.connect
    return factory(binding) if factory is not None else OpenAIModelClient(binding)


@dataclass(frozen=True, slots=True)
class ModelGeneration:
    binding: AdapterBinding
    protocol: ChatProtocol
    first: ModelTransport
    recovery: RequestRecovery
    renew: Callable[[], AdapterBinding] | None
    emit: Callable[[ModelDelta | StreamUsage], None] | None = None

    @classmethod
    def prepare(
        cls, binding: AdapterBinding, recovery: RequestRecovery, *, renew: Callable[[], AdapterBinding] | None = None,
    ) -> ModelGeneration:
        config = binding.config
        protocol = ChatProtocol(
            binding.prompts, binding.provider_host, config.model, binding.transport_id,
            json_object=config.output_transport == "json_object", include_repair_payload=binding.route is None,
            conflicts_with_json_prompt=bool({"tools", "tool_choice", "response_format"}.intersection(config.extra_body or {})),
        )
        return cls(binding, protocol, _connect(binding), recovery, renew)

    def measure_capacity(self, request: StructuredModelRequest[Any]) -> ModelCapacityCheck | None:
        if self.binding.config.capacity is None:
            return None
        return self.first.measure_capacity(
            self.protocol.initial_request(request), stream=request.kind in {"structured", "tool_calling"},
        )

    def generate(
        self, request: StructuredModelRequest[StructuredOutputT], *,
        response_sink: ModelResponseSink | None = None,
        continuation: ModelInvocationContinuation | None = None,
        before_send: Callable[[ModelCapacityCheck | None], None] | None = None,
    ) -> StructuredModelResponse[StructuredOutputT]:
        invocation = continuation or ModelInvocationContinuation.for_request(request, invocation_id=uuid4().hex)
        adapter = self.binding.adapter
        dispatch = ModelDispatch(
            invocation, policy=adapter.retry, retry_limit=self.binding.retry_limit,
            provider=adapter.provider, recovery=self.recovery,
        )
        first = True

        def prepare() -> tuple[int, ModelTransport]:
            nonlocal first
            if first or self.renew is None:
                first = False
                return self.binding.retry_limit, self.first
            binding = self.renew()
            return binding.retry_limit, _connect(binding)

        def send(chat_request: StructuredModelRequest[Any], repair: int) -> ModelResponseRecord:
            return dispatch.send(ModelSend(
                request=request, chat_request=chat_request, invocation=invocation,
                response_sink=response_sink, before_send=before_send, emit=self.emit,
                protocol_repair_no=repair,
            ), prepare=prepare)

        def account(response: StructuredModelResponse[StructuredOutputT]) -> StructuredModelResponse[StructuredOutputT]:
            if not dispatch.retry_count:
                return response
            return replace(response, retry_attempts=response.retry_attempts + dispatch.retry_count,
                           retry_errors=[*dispatch.retry_errors, *response.retry_errors])

        try:
            return account(self.protocol.complete(request, invocation, response_sink, send))
        except Exception as exc:
            if isinstance(getattr(exc, "response", None), StructuredModelResponse):
                exc.response = account(exc.response)
            raise
