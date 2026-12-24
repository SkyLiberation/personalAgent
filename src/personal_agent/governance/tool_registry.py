"""Preset-scoped registration, lookup and change notifications."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Literal, Protocol

from langchain_core.tools import BaseTool

from personal_agent.kernel.contracts.tool import ConversationToolGroup, ToolDefinition


class ToolDefinitionSource(Protocol):
    """Published tools are immutable. Replace objects on any contract or lease change."""

    @property
    def reserved_names(self) -> frozenset[str]: ...

    @property
    def reserved_operations(self) -> frozenset[str]: ...

    def list_tools(self) -> tuple[BaseTool, ...]: ...


@dataclass(frozen=True, slots=True)
class RegisteredTool:
    definition: ToolDefinition
    adapter: BaseTool | None = None

    @property
    def names(self) -> frozenset[str]:
        return frozenset((self.definition.name, self.definition.binding.operation_id, *self.definition.aliases))


@dataclass(frozen=True, slots=True)
class RegistryChange:
    revision: int
    kind: Literal["register", "unregister", "mount", "unmount", "restrict", "restore"]


Dispose = Callable[[], None]


class ToolRegistry(Protocol):
    def register(self, tool: BaseTool | ToolDefinition, *, group: ConversationToolGroup | None = None) -> Dispose: ...
    def register_source(self, source: ToolDefinitionSource) -> Dispose: ...
    def restrict(self, *, allow: frozenset[str] | None = None, deny: frozenset[str] = frozenset()) -> Dispose: ...
    def allows(self, name: str) -> bool: ...
    def subscribe(self, observer: Callable[[RegistryChange], None]) -> AbstractContextManager[None]: ...
    def seal(self, local_names: frozenset[str]) -> None: ...
    def entries(self) -> tuple[RegisteredTool, ...]: ...
    def get_definition(self, name: str) -> ToolDefinition | None: ...
