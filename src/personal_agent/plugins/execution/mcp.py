"""Own deployment-approved MCP catalogs and their connection lifetimes."""

from __future__ import annotations

import logging
import os
import threading
import time
from contextlib import ExitStack
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from langchain_core.tools import BaseTool

from personal_agent.application.conversation.mcp_loading import MCPToolLoading
from personal_agent.capabilities.inventory import MCPSourceState, MCPSourceStatus
from personal_agent.infra.mcp import MCPError, MCPJsonRpcClient
from personal_agent.infra.mcp_transport import credential_environment
from personal_agent.kernel.config_models import MCPConfig, MCPServerConfig
from personal_agent.kernel.contracts.tool import ToolBindingIdentity
from personal_agent.kernel.mcp_names import mcp_loader_name, mcp_tool_name
from personal_agent.orchestration.plugin_api import PluginContribution
from personal_agent.plugins.core.tools.step import ToolDirectory
from personal_agent.tools.mcp import build_mcp_tool

logger = logging.getLogger(__name__)

_CLOSE_TIMEOUT = 5.0
_RECONNECT_ATTEMPTS = 10
_RECONNECT_INITIAL_DELAY = 0.5
_RECONNECT_MAX_DELAY = 30.0

@dataclass(slots=True)
class _Generation:
    identifier: str
    client: MCPJsonRpcClient
    credentials: tuple[str | None, ...] = field(repr=False)
    revision: int = 0
    published_at: float | None = None
    failure: MCPError | None = None
    in_flight: int = 0

    @property
    def lease(self) -> str:
        return f"{self.identifier}:{self.revision}"


@dataclass(frozen=True, slots=True)
class _Catalog:
    lease: str
    discovered_tools: int
    tools: tuple[BaseTool, ...]


def _declared_names(config: MCPServerConfig) -> tuple[str, ...]:
    return (
        mcp_loader_name(config.server_id),
        *(mcp_tool_name(config.server_id, mapping.remote_name) for mapping in config.tools),
    )


class MCPToolSource:
    """Publish only complete catalogs and dispatch only against the current lease."""

    def __init__(self, config: MCPServerConfig) -> None:
        self._config = config
        self._credential_environment = credential_environment(config)
        self.server_id = config.server_id
        self.tool_loading = config.tool_loading
        self._source_instance = uuid4().hex
        self.reserved_names = frozenset(_declared_names(config))
        self.reserved_operations = frozenset(f"mcp:{self.server_id}:{mapping.remote_name}" for mapping in config.tools)
        self._condition = threading.Condition()
        self._generation: _Generation | None = None
        self._last_catalog: _Catalog | None = None
        self._excluded: frozenset[str] = frozenset()
        self._state: MCPSourceState = "connecting"
        self._last_error: str | None = None
        self._cleanup_confirmed = True
        self._attempts = 0
        self._closed = False
        self._worker: threading.Thread | None = None

    def start(self) -> None:
        generation = self._open_generation()
        try:
            self._discover(generation)
        except MCPError as error:
            self._fail_generation(generation.identifier, error)
            if self._config.required:
                raise MCPError(f"MCP server {self.server_id} startup failed: {error}", kind=error.kind) from None
        with self._condition:
            self._worker = threading.Thread(target=self._supervise, name=f"mcp-{self.server_id}", daemon=True)
            self._worker.start()

    def list_tools(self) -> tuple[BaseTool, ...]:
        with self._condition:
            if self._state != "ready" or self._last_catalog is None:
                return ()
            return tuple(tool for tool in self._last_catalog.tools if tool.name not in self._excluded)

    def get_tool(self, name: str) -> BaseTool | None:
        """Resolve an approved mapping for an application-owned execution entry point."""
        with self._condition:
            if self._state != "ready" or self._last_catalog is None:
                return None
            return next((tool for tool in self._last_catalog.tools if tool.name == name), None)

    def exclude(self, names: frozenset[str]) -> None:
        with self._condition:
            self._excluded = self._excluded.union(names)

    def status(self) -> MCPSourceStatus:
        with self._condition:
            generation = self._generation
            catalog = self._last_catalog
            if generation is not None and generation.client.accepts_list_changes:
                if self._config.transport == "stdio":
                    refresh = "stdio"
                elif generation.client.event_stream_ready:
                    refresh = "http_events"
                else:
                    refresh = "response_only"
            else:
                refresh = "response_only"
            return MCPSourceStatus(
                server_id=self.server_id,
                state=self._state,
                discovered_tools=catalog.discovered_tools if catalog else 0,
                mapped_tools=len(catalog.tools) if catalog else 0,
                refresh=refresh,
                last_error=self._last_error,
                cleanup_confirmed=self._cleanup_confirmed,
                in_flight=generation.in_flight if generation is not None else 0,
            )

    def _open_generation(self) -> _Generation:
        identifier = uuid4().hex
        client = MCPJsonRpcClient(
            self._config,
            on_list_changed=lambda: self._list_changed(identifier),
            on_failure=lambda error: self._fail_generation(identifier, error),
        )
        with self._condition:
            if self._closed:
                raise MCPError("MCP source is closed.", kind="disconnected", not_sent=True)
            generation = _Generation(identifier, client, self._credential_values())
            self._generation = generation
            return generation

    def _list_changed(self, identifier: str) -> None:
        with self._condition:
            generation = self._generation
            if generation is None or generation.identifier != identifier or generation.failure is not None:
                return
            generation.revision += 1
            self._state = "refreshing"
            self._condition.notify_all()

    def _fail_generation(self, identifier: str, error: MCPError) -> None:
        with self._condition:
            generation = self._generation
            if generation is None or generation.identifier != identifier or generation.failure is not None:
                return
            generation.failure = error
            self._last_error = str(error)
            self._state = "waiting_credentials" if error.kind == "authorization" else "reconnecting"
            self._condition.notify_all()

    def _discover(self, generation: _Generation) -> None:
        deadline = time.monotonic() + self._config.timeout_seconds
        while True:
            with self._condition:
                if self._generation is not generation:
                    raise MCPError("MCP generation was retired.", kind="disconnected")
                if generation.failure is not None:
                    raise generation.failure
                lease = generation.lease
                first_publish = self._last_catalog is None
            definitions = generation.client.list_tools()
            discovered = {tool.name: tool for tool in definitions}
            tools: list[BaseTool] = []
            for mapping in self._config.tools:
                remote = discovered.get(mapping.remote_name)
                if remote is None:
                    if first_publish:
                        raise MCPError(f"MCP server does not expose tool {mapping.remote_name!r}.", kind="configuration")
                    continue
                tools.append(build_mcp_tool(
                    self._config, mapping, remote, lease, self._invoke, source_instance=self._source_instance,
                ))
            with self._condition:
                if self._generation is not generation:
                    raise MCPError("MCP generation was retired.", kind="disconnected")
                if generation.failure is not None:
                    raise generation.failure
                if lease == generation.lease:
                    self._last_catalog = _Catalog(lease, len(discovered), tuple(tools))
                    if generation.published_at is None:
                        generation.published_at = time.monotonic()
                    self._last_error = None
                    self._state = "ready"
                    return
            if time.monotonic() >= deadline:
                raise MCPError("MCP list changes did not settle before the discovery deadline.", kind="timeout")

    def _invoke(self, identity: ToolBindingIdentity, arguments: dict[str, Any]) -> dict[str, Any]:
        with self._condition:
            generation = self._generation
            if (
                self._state != "ready" or generation is None or self._last_catalog is None
                or identity.generation != self._last_catalog.lease or identity.remote_name is None
            ):
                raise MCPError("MCP tool binding is no longer current.", not_sent=True)
            generation.in_flight += 1
        try:
            return generation.client.call_tool(identity.remote_name, arguments)
        finally:
            with self._condition:
                generation.in_flight -= 1
                self._condition.notify_all()

    def _supervise(self) -> None:
        while True:
            with self._condition:
                self._condition.wait_for(lambda: self._closed or self._state in {"refreshing", "reconnecting", "waiting_credentials"})
                if self._closed:
                    return
                generation = self._generation
            if generation is None:
                return
            if generation.failure is None:
                self._refresh(generation)
            elif not self._reconnect(generation):
                return

    def _refresh(self, generation: _Generation) -> None:
        with self._condition:
            revision = generation.revision
        try:
            self._discover(generation)
        except MCPError as error:
            if error.kind in {"authorization", "disconnected"}:
                self._fail_generation(generation.identifier, error)
                return
            with self._condition:
                if self._generation is generation and generation.failure is None:
                    self._last_error = str(error)
                    if generation.revision == revision:
                        self._state = "failed"

    def _reconnect(self, generation: _Generation) -> bool:
        with self._condition:
            if self._generation is not generation:
                return False
            self._generation = None
            error = generation.failure
            stable = generation.published_at is not None and time.monotonic() - generation.published_at >= _RECONNECT_MAX_DELAY
            if stable:
                self._attempts = 0
        if not self._close_generation(generation):
            return False
        assert error is not None
        if error.kind == "configuration":
            self._stop_retry("failed")
            return False
        if error.kind == "authorization":
            if not self._wait_for_credentials(generation.credentials):
                return False
            self._attempts = 0
        else:
            self._attempts += 1
            if self._attempts > _RECONNECT_ATTEMPTS:
                self._stop_retry("failed")
                return False
            delay = min(_RECONNECT_MAX_DELAY, _RECONNECT_INITIAL_DELAY * 2 ** (self._attempts - 1))
            with self._condition:
                if self._condition.wait_for(lambda: self._closed, timeout=delay):
                    return False
        try:
            replacement = self._open_generation()
        except MCPError:
            return False
        try:
            self._discover(replacement)
        except MCPError as error:
            self._fail_generation(replacement.identifier, error)
        return True

    def _credential_values(self) -> tuple[str | None, ...]:
        return tuple(os.getenv(name) for name in self._credential_environment)

    def _wait_for_credentials(self, previous: tuple[str | None, ...]) -> bool:
        if not self._credential_environment:
            return False
        with self._condition:
            while not self._closed:
                if self._credential_values() != previous:
                    self._state = "reconnecting"
                    return True
                self._condition.wait(timeout=_RECONNECT_INITIAL_DELAY)
        return False

    def _stop_retry(self, state: MCPSourceState) -> None:
        with self._condition:
            if not self._closed:
                self._state = state

    def _close_generation(self, generation: _Generation) -> bool:
        confirmed = generation.client.close()
        if not confirmed:
            self._record_incomplete_cleanup()
        return confirmed

    def _record_incomplete_cleanup(self) -> None:
        with self._condition:
            first = self._cleanup_confirmed
            self._cleanup_confirmed = False
            self._last_error = "MCP transport cleanup did not finish."
            if not self._closed:
                self._state = "failed"
        if first:
            logger.error("MCP server %s transport cleanup did not finish.", self.server_id)

    def close(self) -> None:
        deadline = time.monotonic() + _CLOSE_TIMEOUT
        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._state = "closed"
            generation, self._generation = self._generation, None
            self._condition.notify_all()
        if generation is not None:
            self._close_generation(generation)
        if self._worker is not None:
            self._worker.join(timeout=max(0, deadline - time.monotonic()))
            if self._worker.is_alive():
                self._record_incomplete_cleanup()


def bind_mcp_tools(config: MCPConfig, resources: ExitStack) -> tuple[MCPToolSource, ...]:
    if not config.enabled:
        return ()
    servers = tuple(server for server in config.servers if server.enabled and server.tools)
    server_ids: set[str] = set()
    names: set[str] = set()
    for server in servers:
        if server.server_id in server_ids:
            raise MCPError(f"Duplicate MCP server ID {server.server_id!r}.", kind="configuration")
        server_ids.add(server.server_id)
        for name in _declared_names(server):
            if name in names:
                raise MCPError(f"MCP tool or loader name {name!r} collides with another mapping.", kind="configuration")
            names.add(name)

    sources = tuple(MCPToolSource(server) for server in servers)
    with ExitStack() as startup:
        for source in sources:
            startup.callback(source.close)
            source.start()
        resources.enter_context(startup.pop_all())
    return sources


def mcp_tools(sources: tuple[MCPToolSource, ...], loading: MCPToolLoading) -> PluginContribution:
    return PluginContribution(sources=sources, directory=ToolDirectory(loading.handler, loading.project),
                              prompt_providers=(loading.guidance(),))
