"""Publish model routes and enforce their visibility and live egress grants."""

from __future__ import annotations

import hashlib
import ipaddress
import os
from dataclasses import dataclass, field
from threading import Lock
from typing import Literal, Mapping
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from pydantic import ValidationError

from personal_agent.capabilities.contracts.model import (
    ModelCallIntent,
    ModelDispatchRoute,
    ModelEgressDestination,
    ModelInfo,
    ModelRouteOption,
    ModelSelection,
    ModelSelectionUnavailable,
)
from personal_agent.capabilities.model_resolution import ModelInvocationAdmission
from personal_agent.infra.model_providers import (
    ModelAdapter,
    register_adapters,
    resolve_adapter,
)
from personal_agent.kernel.config import Settings
from personal_agent.kernel.config_models import (
    SessionModelRouteConfig,
    StructuredConfig,
)
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.kernel.model_provider import (
    ModelProviderConfigurationError,
    ModelProviderPolicy,
    resolve_model_provider,
)


@dataclass(frozen=True, slots=True)
class RouteVersion:
    option: ModelRouteOption
    config: StructuredConfig = field(repr=False)
    adapter: ModelAdapter
    policy: ModelProviderPolicy
    destination: ModelEgressDestination
    allowed_principals: frozenset[AuthenticatedPrincipal] | None
    version: str

    def allows(self, principal: AuthenticatedPrincipal) -> bool:
        return self.allowed_principals is None or principal in self.allowed_principals

    def info(self, selection: ModelSelection, *, fixed: bool) -> ModelInfo:
        return ModelInfo(
            provider=self.adapter.provider, option=self.option, route=self.dispatch_route(selection),
            capacity=self.config.capacity, retry_policy=self.adapter.retry,
            output_transport=self.config.output_transport, fixed=fixed,
        )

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
    adapters: Mapping[str, ModelAdapter],
    label: str,
    declared_efforts: tuple[str, ...] | None = None,
    credential_ref: str = "structured",
    trust: Literal["external", "local"] = "external",
    allowed_principals: tuple[AuthenticatedPrincipal, ...] | None = None,
) -> RouteVersion:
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
    adapter = resolve_adapter(base_url=config.base_url, provider=config.provider, adapters=adapters)
    policy = adapter.parameters()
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
        transport_id=hashlib.sha256("\0".join((route_id, endpoint, trust, adapter.provider, credential_ref)).encode()).hexdigest(),
        trust=trust,
    )
    return RouteVersion(
        ModelRouteOption(route_id=route_id, model_id=config.model, label=label, efforts=efforts),
        config, adapter, policy, destination,
        frozenset(allowed_principals) if allowed_principals is not None else None,
        uuid4().hex,
    )


class ModelRoutes:
    """One deployment. Readers retain the last valid generation during discovery."""

    def __init__(self, settings: Settings, adapters: list[ModelAdapter]) -> None:
        self._lock = Lock()
        self._adapters = register_adapters(adapters)
        self._admission = ModelInvocationAdmission()
        self._routes: dict[str, RouteVersion] = {}
        self._transport_ids: dict[str, str] = {}
        self._refresh_lock = Lock()
        self._closed = False
        self._default = settings.structured.model_copy(deep=True)
        self._principals = settings.session_model_default_principals
        self._configured = tuple(route.model_copy(deep=True) for route in settings.session_model_routes)
        self.refresh()

    def close(self) -> None:
        with self._refresh_lock, self._lock:
            self._closed = True
            self._routes.clear()
            self._adapters = {}

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("模型服务已关闭")

    def _discover(self) -> tuple[SessionModelRouteConfig, ...]:
        candidates = list(self._configured)
        for adapter in self._adapters.values():
            if adapter.discover is None:
                continue
            for route in adapter.discover():
                if not isinstance(route, SessionModelRouteConfig):
                    raise TypeError("发现的模型路线必须是 SessionModelRouteConfig")
                config = route.configuration
                if resolve_model_provider(config.base_url, config.provider) != adapter.provider:
                    raise ValueError("适配器不能发布其他提供方的路线")
                candidates.append(route)
        return tuple(candidates)

    def refresh(self) -> None:
        """Serialize publishers. Discovery and validation never block readers of the last good snapshot."""
        with self._refresh_lock:
            self._require_open()
            self._publish(self._discover())

    def _publish(self, candidates: tuple[SessionModelRouteConfig, ...]) -> None:
        routes: dict[str, RouteVersion] = {}
        if self._default.base_url or self._default.provider or self._default.api_key:
            routes["default"] = _route_version(
                "default", self._default, label=self._default.model, adapters=self._adapters,
                allowed_principals=self._principals,
            )
        for route in candidates:
            if route.route_id in routes:
                raise ValueError(f"duplicate session model route {route.route_id!r}")
            routes[route.route_id] = _route_version(
                route.route_id,
                route.configuration.model_copy(update={"api_key": os.getenv(route.credential_env)}),
                label=route.label, adapters=self._adapters, declared_efforts=route.efforts,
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

    def default_selection(self) -> ModelSelection:
        with self._lock:
            self._require_open()
            model = self._default.model
        return ModelSelection(route_id="default", model_id=model)

    def _visible(self, principal: AuthenticatedPrincipal) -> tuple[RouteVersion, ...]:
        with self._lock:
            self._require_open()
            return tuple(route for route in self._routes.values()
                         if route.allows(principal) and route.config.base_url and route.config.api_key)

    def list_providers(self, principal: AuthenticatedPrincipal) -> tuple[str, ...]:
        return tuple(dict.fromkeys(route.adapter.provider for route in self._visible(principal)))

    def list_models(self, principal: AuthenticatedPrincipal) -> tuple[ModelRouteOption, ...]:
        return tuple(route.option for route in self._visible(principal))

    def _published(self, selection: ModelSelection, principal: AuthenticatedPrincipal) -> RouteVersion:
        version = self._routes.get(selection.route_id)
        if version is None or not version.config.base_url:
            raise ModelSelectionUnavailable(selection, "model_route_missing")
        if not version.allows(principal):
            raise ModelSelectionUnavailable(selection, "model_route_denied")
        if version.option.model_id != selection.model_id:
            raise ModelSelectionUnavailable(selection, "model_not_published")
        return version

    @property
    def has_fixed_model(self) -> bool:
        with self._lock:
            self._require_open()
            config = self._default
            return bool(config.api_key and config.base_url and config.model)

    def resolve(
        self, selection: ModelSelection, principal: AuthenticatedPrincipal | None,
    ) -> tuple[RouteVersion, ModelInfo]:
        with self._lock:
            self._require_open()
            version = self._routes.get("default") if principal is None else self._published(selection, principal)
            if version is None:
                raise ModelSelectionUnavailable(selection, "model_route_missing")
        if not version.config.api_key or not version.config.base_url:
            raise ModelSelectionUnavailable(selection, "model_credentials_missing")
        if version.option.model_id != selection.model_id:
            raise ModelSelectionUnavailable(selection, "model_not_published")
        return version, version.info(selection, fixed=principal is None)

    def resolve_model_info(self, selection: ModelSelection, *, principal: AuthenticatedPrincipal) -> ModelInfo:
        if principal is None:
            raise PermissionError("会话模型需要已认证主体")
        return self.resolve(selection, principal)[1]

    def transport_identity(self, selection: ModelSelection, *, principal: AuthenticatedPrincipal) -> str:
        with self._lock:
            return self._published(selection, principal).destination.transport_id

    def authorize_dispatch(
        self, version: RouteVersion, selection: ModelSelection,
        principal: AuthenticatedPrincipal | None, intent: ModelCallIntent,
    ) -> None:
        """Validate the prepared destination against current grants at each physical send."""
        with self._lock:
            self._require_open()
            allowed = self._routes["default"] if principal is None else self._published(selection, principal)
            if version.destination != allowed.destination or allowed.option.model_id != selection.model_id:
                raise ModelSelectionUnavailable(selection, "model_route_changed")
            if not allowed.config.api_key:
                raise ModelSelectionUnavailable(selection, "model_credentials_missing")
            self._admission.grant(
                intent, provider=version.adapter.provider, model=selection.model_id, destination=version.destination,
            )
