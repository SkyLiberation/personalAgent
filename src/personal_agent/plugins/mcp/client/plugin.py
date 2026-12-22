"""Bind the MCP client once per deployment and expose it only to selected presets."""

from collections.abc import Iterator
from contextlib import ExitStack

from personal_agent.kernel.config import Settings
from personal_agent.orchestration.plugin_api import Plugin, PluginContribution
from personal_agent.plugins.core.tools.step import ToolDirectory

from .infra.rpc import MCPError
from .loading import MCPToolLoading
from .source import MCPToolSource, declared_names


def open_sources(settings: Settings) -> Iterator[tuple[MCPToolSource, ...]]:
    config = settings.mcp
    if not config.enabled or "mcp" not in settings.active_plugins:
        yield ()
        return

    servers = tuple(server for server in config.servers if server.enabled and server.tools)
    server_ids: set[str] = set()
    names: set[str] = set()
    for server in servers:
        if server.server_id in server_ids:
            raise MCPError(f"Duplicate MCP server ID {server.server_id!r}.", kind="configuration")
        server_ids.add(server.server_id)
        for name in declared_names(server):
            if name in names:
                raise MCPError(f"MCP tool or loader name {name!r} collides with another mapping.", kind="configuration")
            names.add(name)

    sources = tuple(MCPToolSource(server) for server in servers)
    with ExitStack() as resources:
        for source in sources:
            resources.callback(source.close)
            source.start()
        yield sources


def contribute(sources: tuple[MCPToolSource, ...], loading: MCPToolLoading) -> PluginContribution:
    return PluginContribution(
        sources=sources,
        directory=ToolDirectory(loading.handler, loading.project),
        prompt_providers=(loading.guidance(),),
    )


PLUGIN = Plugin(contribute, services=(MCPToolLoading,))
