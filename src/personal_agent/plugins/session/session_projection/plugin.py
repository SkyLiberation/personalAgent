"""Register deployment-owned state and manage its readers and subscriptions."""

from collections.abc import Iterator

from personal_agent.orchestration.plugin_api import Plugin
from personal_agent.orchestration.session_host import SessionHost

from .cache import ProjectionCache
from .registry import ProjectionCatalog, ProjectionRegistry
from .replay import ProjectionSource


def projection_registry(
    source: ProjectionSource, host: SessionHost, catalog: ProjectionCatalog, cache: ProjectionCache,
) -> Iterator[ProjectionRegistry]:
    registry = ProjectionRegistry(source, host.preflight_web, catalog, cache)
    try:
        yield registry
    finally:
        registry.close()


PLUGIN = Plugin(host_services=(projection_registry,))
