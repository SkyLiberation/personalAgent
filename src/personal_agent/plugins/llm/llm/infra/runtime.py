"""Bind a model selection to a one-shot call, renewing transport only for another physical send."""

from dataclasses import dataclass
from functools import partial
from typing import Any, Never

from personal_agent.capabilities.contracts.model import (
    ModelCatalog,
    ModelInfo,
    ModelInvocationContinuation,
    ModelResponseSink,
    ModelSelection,
    ModelSelectionUnavailable,
    PreparedModelCall,
    StructuredModelRequest,
    StructuredModelResponse,
    StructuredOutputT,
)
from personal_agent.capabilities.contracts.model_failure import RequestRecovery
from personal_agent.infra.model_providers import AdapterBinding
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.kernel.prompt_registry import PromptCatalog

from .catalog import ModelRoutes, RouteVersion
from .chat_protocol import ChatProtocol
from .dispatch import ModelDispatchRequired, replay_terminal_provider_failure
from .generation import ModelGeneration
from .observation import TracePayloadPolicy
from .prepared_call import PreparedCall


@dataclass(frozen=True, slots=True)
class LlmRuntime:
    _routes: ModelRoutes
    _prompts: PromptCatalog
    _recovery: RequestRecovery
    _trace_policy: TracePayloadPolicy | None

    @property
    def catalog(self) -> ModelCatalog:
        return self._routes

    def prepare_fixed(self) -> PreparedModelCall:
        """Only deployment-bound consumers use the default without a user selection."""
        return self._prepare(self._routes.default_selection(), None, None)

    def prepare_call(
        self, selection: ModelSelection, *, principal: AuthenticatedPrincipal, expected_transport_id: str | None = None,
    ) -> PreparedModelCall:
        if principal is None:
            raise PermissionError("会话模型需要已认证主体")
        return self._prepare(selection, principal, expected_transport_id)

    def _prepare(
        self, selection: ModelSelection, principal: AuthenticatedPrincipal | None, expected_transport_id: str | None,
    ) -> PreparedModelCall:
        first, info = self._routes.resolve(selection, principal)
        if expected_transport_id is not None and info.route.transport_id != expected_transport_id:
            raise ModelSelectionUnavailable(selection, "model_route_changed")

        def bind(version: RouteVersion, current: ModelInfo) -> AdapterBinding:
            return AdapterBinding(
                adapter=version.adapter, config=version.config.model_copy(deep=True),
                policy=version.policy, prompts=self._prompts,
                route=None if current.fixed else current.route,
                authorize=partial(self._routes.authorize_dispatch, version, selection, principal),
                trust_environment=version.destination.trust != "local",
            )

        def renew() -> AdapterBinding:
            return bind(*self._routes.resolve(selection, principal))

        generation = ModelGeneration.prepare(bind(first, info), self._recovery, renew=renew)
        return PreparedCall(info, generation, trace_payload_policy=self._trace_policy)

    def recover(
        self, request: StructuredModelRequest[StructuredOutputT], *, continuation: ModelInvocationContinuation,
        response_sink: ModelResponseSink | None = None,
    ) -> StructuredModelResponse[StructuredOutputT] | None:
        if not continuation.response_records:
            replay_terminal_provider_failure(continuation)
            return None
        if request.kind != "tool_calling":
            raise ValueError("session model recovery requires a native action request")
        record = continuation.response_records[0]
        protocol = ChatProtocol(self._prompts, record.provider_host, record.requested_model, record.transport_id)

        def missing(_request: StructuredModelRequest[Any], _repair: int) -> Never:
            replay_terminal_provider_failure(continuation)
            raise ModelDispatchRequired

        try:
            return protocol.complete(request, continuation, response_sink, missing)
        except ModelDispatchRequired:
            return None
