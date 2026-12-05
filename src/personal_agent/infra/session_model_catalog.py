"""Deployment-owned model routes for primary Conversation decisions."""

from __future__ import annotations

import hashlib
import ipaddress
import os
from dataclasses import dataclass
from threading import Lock
from typing import Any, Callable, Literal
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from pydantic import ValidationError

from personal_agent.capabilities.contracts.model import (
    ModelCallIntent,
    ModelCapacityCheck,
    ModelDispatchRoute,
    ModelEgressDestination,
    ModelInvocationContinuation,
    ModelResponseSink,
    ModelRouteOption,
    ModelSelection,
    ModelSelectionUnavailable,
    PreparedModelCall,
    StructuredModelClient,
    StructuredModelRequest,
    StructuredModelResponse,
    StructuredOutputT,
)
from personal_agent.capabilities.model_resolution import ModelInvocationAdmission
from personal_agent.infra.model_providers import build_provider_policy
from personal_agent.infra.structured_model import (
    FullTracePayloadPolicy,
    ObservedStructuredModelClient,
    OpenAIModelClient,
    RedactedTracePayloadPolicy,
    RetryingStructuredModelClient,
    TracePayloadPolicy,
    recover_chat_model_response,
)
from personal_agent.kernel.config import Settings
from personal_agent.kernel.config_models import StructuredConfig
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.kernel.model_provider import (
    ModelProviderConfigurationError,
    ModelProviderPolicy,
    resolve_model_provider,
)
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS


@dataclass(frozen=True, slots=True)
class _RouteVersion:
    option: ModelRouteOption
    config: StructuredConfig
    provider: str
    policy: ModelProviderPolicy
    destination: ModelEgressDestination
    allowed_principals: frozenset[AuthenticatedPrincipal] | None
    version: str

    def allows(self, principal: AuthenticatedPrincipal) -> bool:
        return self.allowed_principals is None or principal in self.allowed_principals

    def dispatch_route(self, selection: ModelSelection) -> ModelDispatchRoute:
        explicit = selection.explicit_effort
        parameters = {"model": selection.model_id}
        if explicit is not None:
            if explicit not in self.option.efforts:
                raise ModelSelectionUnavailable(selection, "model_effort_unsupported")
            parameters["reasoning_effort"] = explicit
        try:
            wire = self.policy.prepare_chat_parameters(parameters, defaults=self.config.extra_body)
        except (ModelProviderConfigurationError, ValidationError) as exc:
            raise ModelSelectionUnavailable(selection, "model_effort_unsupported") from exc
        effective = wire.get("reasoning_effort")
        source = "explicit" if explicit is not None else "deployment_default" if effective is not None else "provider_default"
        return ModelDispatchRoute(
            **selection.model_dump(), effective_effort=effective, effort_source=source,
            version=self.version, transport_id=self.destination.transport_id,
            transport_retry_limit=max(0, self.config.max_retries),
        )


def _route_version(
    route_id: str,
    config: StructuredConfig,
    *,
    label: str,
    declared_efforts: tuple[str, ...] | None = None,
    credential_ref: str = "structured",
    trust: Literal["external", "local"] = "external",
    allowed_principals: tuple[AuthenticatedPrincipal, ...] | None = None,
) -> _RouteVersion:
    config = config.model_copy(deep=True)
    endpoint = config.base_url or ""
    if endpoint:
        parts = urlsplit(endpoint)
        if (parts.scheme not in {"http", "https"} or not parts.hostname
                or parts.username is not None or parts.password is not None
                or parts.query or parts.fragment):
            raise ValueError(f"invalid endpoint for session model route {route_id!r}")
        endpoint = str(httpx.URL(endpoint)).rstrip("/") + "/"
        config.base_url = endpoint
        if trust == "local":
            # A local egress grant may address only a literal loopback endpoint.
            try:
                is_loopback = ipaddress.ip_address(parts.hostname).is_loopback
            except ValueError:
                is_loopback = False
            if not is_loopback:
                raise ValueError(f"local session model route {route_id!r} requires a loopback IP")
    provider = resolve_model_provider(config.base_url, config.provider)
    policy = build_provider_policy(base_url=config.base_url, provider=provider)
    efforts = declared_efforts if declared_efforts is not None else policy.published_reasoning_efforts(config.model)
    for effort in efforts:
        try:
            wire = policy.prepare_chat_parameters(
                {"model": config.model, "reasoning_effort": effort}, defaults=config.extra_body,
            )
        except (ModelProviderConfigurationError, ValidationError) as exc:
            raise ValueError(f"unsupported effort {effort!r} for session model route {route_id!r}") from exc
        if wire.get("reasoning_effort") != effort:
            raise ValueError(f"effort {effort!r} cannot be sent on session model route {route_id!r}")
    destination = ModelEgressDestination(
        transport_id=hashlib.sha256("\0".join((route_id, endpoint, trust, provider, credential_ref)).encode()).hexdigest(),
        trust=trust,
    )
    return _RouteVersion(
        ModelRouteOption(route_id=route_id, model_id=config.model, label=label, efforts=efforts),
        config, provider, policy, destination,
        frozenset(allowed_principals) if allowed_principals is not None else None,
        uuid4().hex,
    )


class DeployedSessionModelCatalog:
    def __init__(
        self,
        settings: Settings,
        *,
        prompts: PromptCatalog = DEFAULT_PROMPTS,
        trace_payload_policy: TracePayloadPolicy | None = None,
    ) -> None:
        self._lock = Lock()
        self._admission = ModelInvocationAdmission()
        self._prompts = prompts
        self._trace_payload_policy = trace_payload_policy
        self._routes: dict[str, _RouteVersion] = {}
        self._transport_ids: dict[str, str] = {}
        self.replace(settings)

    def replace(self, settings: Settings) -> None:
        """Validate every registration before atomically publishing one version set."""
        routes = {"default": _route_version(
            "default", settings.structured, label=settings.structured.model,
            allowed_principals=settings.session_model_default_principals,
        )}
        for route in settings.session_model_routes:
            if route.route_id in routes:
                raise ValueError(f"duplicate session model route {route.route_id!r}")
            routes[route.route_id] = _route_version(
                route.route_id,
                route.configuration.model_copy(update={"api_key": os.getenv(route.credential_env)}),
                label=route.label, declared_efforts=route.efforts,
                credential_ref=route.credential_env, trust=route.trust,
                allowed_principals=route.allowed_principals,
            )
        with self._lock:
            for route_id, version in routes.items():
                previous = self._transport_ids.get(route_id)
                if previous is not None and previous != version.destination.transport_id:
                    raise ValueError(f"session model route {route_id!r} changed its egress destination")
            self._transport_ids.update({key: route.destination.transport_id for key, route in routes.items()})
            self._routes = routes

    def default_selection(self, principal: AuthenticatedPrincipal) -> ModelSelection:
        with self._lock:
            model = self._routes["default"].option.model_id
        return ModelSelection(route_id="default", model_id=model)

    def options(self, principal: AuthenticatedPrincipal) -> tuple[ModelRouteOption, ...]:
        with self._lock:
            return tuple(route.option for route in self._routes.values()
                         if route.allows(principal) and route.config.base_url and route.config.api_key)

    def _published(self, selection: ModelSelection, principal: AuthenticatedPrincipal) -> _RouteVersion:
        version = self._routes.get(selection.route_id)
        if version is None or not version.config.base_url:
            raise ModelSelectionUnavailable(selection, "model_route_missing")
        if not version.allows(principal):
            raise ModelSelectionUnavailable(selection, "model_route_denied")
        if version.option.model_id != selection.model_id:
            raise ModelSelectionUnavailable(selection, "model_not_published")
        return version

    def _prepare_version(
        self, selection: ModelSelection, principal: AuthenticatedPrincipal,
    ) -> tuple[_RouteVersion, ModelDispatchRoute]:
        with self._lock:
            version = self._published(selection, principal)
        if not version.config.api_key:
            raise ModelSelectionUnavailable(selection, "model_credentials_missing")
        return version, version.dispatch_route(selection)

    def validate_selection(self, selection: ModelSelection, *, principal: AuthenticatedPrincipal) -> None:
        self._prepare_version(selection, principal)

    def transport_identity(self, selection: ModelSelection, *, principal: AuthenticatedPrincipal) -> str:
        with self._lock:
            return self._published(selection, principal).destination.transport_id

    def prepare(self, selection: ModelSelection, *, principal: AuthenticatedPrincipal,
                expected_transport_id: str | None = None) -> PreparedModelCall:
        first, route = self._prepare_version(selection, principal)
        if expected_transport_id is not None and route.transport_id != expected_transport_id:
            raise ModelSelectionUnavailable(selection, "model_route_changed")

        def make_adapter(version: _RouteVersion, dispatch_route: ModelDispatchRoute) -> OpenAIModelClient:
            def authorize(intent: ModelCallIntent) -> None:
                with self._lock:
                    allowed = self._published(selection, principal)
                    if version.destination != allowed.destination:
                        raise ModelSelectionUnavailable(selection, "model_route_changed")
                    if not allowed.config.api_key:
                        raise ModelSelectionUnavailable(selection, "model_credentials_missing")
                    self._admission.grant(intent, provider=version.provider, model=selection.model_id,
                                          destination=version.destination)

            return OpenAIModelClient(
                version.config, provider_policy=version.policy, prompts=self._prompts,
                route=dispatch_route, authorize_dispatch=authorize,
                trust_environment=version.destination.trust != "local",
            )

        def prepare_next() -> OpenAIModelClient:
            version, dispatch_route = self._prepare_version(selection, principal)
            return make_adapter(version, dispatch_route)

        return _PreparedSessionCall(selection, route, make_adapter(first, route), prepare_next,
                                    trace_payload_policy=self._trace_payload_policy)

    def recover(
        self,
        request: StructuredModelRequest[StructuredOutputT],
        *,
        continuation: ModelInvocationContinuation,
        response_sink: ModelResponseSink | None = None,
    ) -> StructuredModelResponse[StructuredOutputT] | None:
        return recover_chat_model_response(request, continuation=continuation,
                                           response_sink=response_sink, prompts=self._prompts)


class _SessionCallDispatch:
    """Reuse the first physical adapter once, then resolve the same Step selection."""

    def __init__(self, first: OpenAIModelClient, next_adapter: Callable[[], OpenAIModelClient]) -> None:
        self._first = first
        self._unused_first: OpenAIModelClient | None = first
        self._next = next_adapter

    def _take_adapter(self) -> OpenAIModelClient:
        if self._unused_first is not None:
            adapter, self._unused_first = self._unused_first, None
            return adapter
        return self._next()

    def measure_capacity(self, request: StructuredModelRequest[Any]) -> ModelCapacityCheck | None:
        return self._first.measure_capacity(request)

    def generate(
        self,
        request: StructuredModelRequest[StructuredOutputT],
        *,
        response_sink: ModelResponseSink | None = None,
        continuation: ModelInvocationContinuation | None = None,
        before_send: Callable[[], None] | None = None,
    ) -> StructuredModelResponse[StructuredOutputT]:
        return self._first.generate(request, continuation=continuation, response_sink=response_sink,
                                    before_send=before_send, dispatch_adapter=self._take_adapter)


class _PreparedSessionCall:
    def __init__(
        self,
        selection: ModelSelection,
        route: ModelDispatchRoute,
        first: OpenAIModelClient,
        next_adapter: Callable[[], OpenAIModelClient],
        *,
        trace_payload_policy: TracePayloadPolicy | None,
    ) -> None:
        self._selection = selection
        self._route = route
        self._dispatch = _SessionCallDispatch(first, next_adapter)
        self._trace_payload_policy = trace_payload_policy
        self._lock = Lock()
        self._submitted = False

    def measure_capacity(self, request: StructuredModelRequest[Any]) -> ModelCapacityCheck | None:
        return self._dispatch.measure_capacity(request)

    def generate(
        self,
        request: StructuredModelRequest[StructuredOutputT],
        *,
        response_sink: ModelResponseSink | None = None,
        continuation: ModelInvocationContinuation | None = None,
        before_send: Callable[[], None] | None = None,
    ) -> StructuredModelResponse[StructuredOutputT]:
        with self._lock:
            if self._submitted:
                raise ModelSelectionUnavailable(self._selection, "prepared_model_call_consumed")
            self._submitted = True
        if request.kind != "tool_calling":
            raise ValueError("session model dispatch requires a native action request")
        retries_left = self._route.transport_retry_limit
        if continuation is not None:
            continuation.validate_request(request)
            dispatched = tuple(attempt for attempt in continuation.attempts if attempt.dispatched)
            if any(attempt.route is not None and (
                    attempt.route.transport_id != self._route.transport_id
                    or attempt.route.route_id != self._selection.route_id
                    or attempt.route.model_id != self._selection.model_id
                    or attempt.route.explicit_effort != self._selection.explicit_effort)
                   for attempt in dispatched):
                raise ModelSelectionUnavailable(self._selection, "model_route_changed")
            if dispatched and dispatched[0].route is not None:
                retries_left = min(retries_left, dispatched[0].route.transport_retry_limit)
            retries_left -= sum(1 for attempt in dispatched if attempt.transport_retry)
            responded = {record.attempt_id for record in continuation.response_records}
            if dispatched and dispatched[-1].attempt_id not in responded:
                if retries_left <= 0:
                    raise ModelSelectionUnavailable(self._selection, "model_retry_budget_exhausted")
                retries_left -= 1
                continuation = continuation.model_copy(update={"next_dispatch_is_transport_retry": True})
        client: StructuredModelClient = RetryingStructuredModelClient(self._dispatch, max_retries=retries_left)
        if self._trace_payload_policy is not None:
            client = ObservedStructuredModelClient(client, self._trace_payload_policy)
        return client.generate(request, continuation=continuation, response_sink=response_sink, before_send=before_send)


def build_session_model_catalog(
    settings: Settings,
    *,
    prompts: PromptCatalog = DEFAULT_PROMPTS,
    trace_payload_policy: TracePayloadPolicy | None = None,
) -> DeployedSessionModelCatalog:
    if trace_payload_policy is None and settings.langsmith.enabled:
        trace_payload_policy = FullTracePayloadPolicy() if settings.langsmith.upload_inputs else RedactedTracePayloadPolicy()
    return DeployedSessionModelCatalog(settings, prompts=prompts, trace_payload_policy=trace_payload_policy)
