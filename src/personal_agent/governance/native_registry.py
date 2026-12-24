"""Native tool registry for one preset. No gateway or application dependencies."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from threading import Lock
from uuid import uuid4

from langchain_core.tools import BaseTool

from personal_agent.kernel.contracts.tool import ConversationToolGroup, ToolDefinition
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.subscriptions import Bindings, notify
from personal_agent.tools.base import tool_definition

from .tool_registry import (
    Dispose,
    RegisteredTool,
    RegistryChange,
    ToolDefinitionSource,
    ToolRegistry,
)


def native_registry(prompts: PromptCatalog) -> ToolRegistry:
    return NativeToolRegistry(prompts)


@dataclass(slots=True)
class _Catalog:
    source: ToolDefinitionSource
    entries: tuple[RegisteredTool, ...] = ()


@dataclass(frozen=True, slots=True)
class _Mount:
    names: frozenset[str]
    item: RegisteredTool | _Catalog
    identity: str | None = None


@dataclass(frozen=True, slots=True)
class _Restriction:
    allow: frozenset[str] | None
    deny: frozenset[str]

    def permits(self, entry: RegisteredTool) -> bool:
        return (self.allow is None or entry.definition.name in self.allow) and not self.deny.intersection(entry.names)


class NativeToolRegistry:
    def __init__(self, prompts: PromptCatalog) -> None:
        self._prompts = prompts
        self._lock = Lock()
        self._mounts: dict[object, _Mount] = {}
        self._by_name: dict[str, _Mount] = {}
        self._restrictions: dict[object, _Restriction] = {}
        self._protected: frozenset[str] | None = None
        self._changes = Bindings[Callable[[RegistryChange], None]]()
        self._revision = 0

    def subscribe(self, observer: Callable[[RegistryChange], None]) -> AbstractContextManager[None]:
        return self._changes.bind(observer)

    def seal(self, local_names: frozenset[str]) -> None:
        """Reserve the preset's static names for its bound handlers, including after removal."""
        with self._lock:
            if self._protected is not None:
                raise RuntimeError("工具装配已结束")
            names = self._reserved_names()
            self._check_name_collisions(local_names, names)
            self._protected = names | local_names

    def register(self, tool: BaseTool | ToolDefinition, *, group: ConversationToolGroup | None = None) -> Dispose:
        entry = self._entry(tool, group=group)
        return self._install(_Mount(entry.names, entry))

    def register_source(self, source: ToolDefinitionSource) -> Dispose:
        catalog = _Catalog(source)
        mount = _Mount(source.reserved_names | source.reserved_operations, catalog)
        self._source_entries(catalog)
        return self._install(mount)

    def restrict(self, *, allow: frozenset[str] | None = None, deny: frozenset[str] = frozenset()) -> Dispose:
        return self._install(_Restriction(None if allow is None else frozenset(allow), frozenset(deny)))

    def _install(self, item: _Mount | _Restriction) -> Dispose:
        token = object()
        with self._lock:
            if isinstance(item, _Restriction):
                self._restrictions[token] = item
                added, removed = "restrict", "restore"
            else:
                self._check_name_collisions(item.names, self._reserved_names())
                if self._protected is not None:
                    item = replace(item, identity=uuid4().hex)
                self._mounts[token] = item
                for name in item.names:
                    self._by_name[name] = item
                added, removed = (("register", "unregister") if isinstance(item.item, RegisteredTool)
                                  else ("mount", "unmount"))
            self._revision += 1
            change = RegistryChange(self._revision, added)
        notify(self._changes, change)

        def dispose() -> None:
            with self._lock:
                mount = self._mounts.pop(token, None)
                if mount is not None:
                    for name in mount.names:
                        del self._by_name[name]
                elif self._restrictions.pop(token, None) is None:
                    return
                self._revision += 1
                change = RegistryChange(self._revision, removed)
            notify(self._changes, change)

        return dispose

    def _entry(self, tool: BaseTool | ToolDefinition, *, group: ConversationToolGroup | None = None) -> RegisteredTool:
        entry = (RegisteredTool(tool) if isinstance(tool, ToolDefinition)
                 else RegisteredTool(tool_definition(tool, prompts=self._prompts, group=group), adapter=tool))
        definition = entry.definition
        if (len(set(definition.aliases)) != len(definition.aliases)
                or {definition.name, definition.binding.operation_id}.intersection(definition.aliases)):
            raise ValueError(f"{definition.name!r} has conflicting aliases")
        return entry

    def _reserved_names(self) -> frozenset[str]:
        return (self._protected or frozenset()).union(self._by_name)

    @staticmethod
    def _check_name_collisions(names: frozenset[str], occupied: frozenset[str]) -> None:
        collisions = names & occupied
        if collisions:
            labels = ", ".join(sorted(collisions))
            raise ValueError(f"Tool binding names or identifiers already registered: {labels}")

    def _source_entries(self, catalog: _Catalog) -> tuple[RegisteredTool, ...]:
        source = catalog.source
        published = source.list_tools()
        previous = catalog.entries
        if len(previous) == len(published) and all(
            entry.adapter is tool for entry, tool in zip(previous, published)
        ):
            return previous
        entries = tuple(self._entry(tool) for tool in published)
        reserved_names = source.reserved_names
        reserved_ids = reserved_names | source.reserved_operations
        names: set[str] = set()
        for entry in entries:
            definition = entry.definition
            if not {definition.name, *definition.aliases} <= reserved_names:
                raise ValueError(f"Tool {definition.name!r} publishes an unreserved name or alias")
            if definition.binding.operation_id not in reserved_ids:
                raise ValueError(f"Tool {definition.name!r} publishes an unreserved operation identifier")
            self._check_name_collisions(entry.names, names)
            names.update(entry.names)
        catalog.entries = entries
        return entries

    def allows(self, name: str) -> bool:
        with self._lock:
            return all((rule.allow is None or name in rule.allow) and name not in rule.deny
                       for rule in self._restrictions.values())

    def _resolve(self, name: str | None) -> tuple[RegisteredTool, ...]:
        # A source may need its own lock. Never enter it under the registry lock.
        with self._lock:
            if name is None:
                mounts = tuple(self._mounts.values())
            elif (mount := self._by_name.get(name)) is not None:
                mounts = (mount,)
            else:
                return ()
            restrictions = tuple(self._restrictions.values())
        visible = []
        for mount in mounts:
            entries = ((mount.item,) if isinstance(mount.item, RegisteredTool) else self._source_entries(mount.item))
            for entry in entries:
                if not entry.names <= mount.names:
                    raise ValueError("工具源发布了挂载范围以外的名称")
                if name is not None and name not in entry.names:
                    continue
                if not all(rule.permits(entry) for rule in restrictions):
                    continue
                if mount.identity is not None:
                    # A replacement must never accept a previously issued step, even for an identical schema.
                    binding = entry.definition.binding
                    version = f"{binding.definition_version}@{mount.identity}"
                    entry = replace(entry, definition=replace(entry.definition, binding=binding.model_copy(
                        update={"definition_version": version})))
                visible.append(entry)
        return tuple(visible)

    def entries(self) -> tuple[RegisteredTool, ...]:
        return self._resolve(None)

    def get_definition(self, name: str) -> ToolDefinition | None:
        entries = self._resolve(name)
        return entries[0].definition if entries else None
