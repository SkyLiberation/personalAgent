"""Bind the local child execution identity to its deployment-scoped file targets."""

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
import json
import os
from pathlib import Path, PureWindowsPath
from threading import Lock

from pydantic import BaseModel

from personal_agent.application.conversation.context_materialization import FILE_READ_CAPABILITIES
from personal_agent.application.conversation.deferred_journal import DeferredConversationJournal
from personal_agent.application.conversation.models import ActionObservation, InteractionTrace
from personal_agent.application.conversation.session_inbox import submitted_turn_id
from personal_agent.application.delegation import ChildActivation
from personal_agent.kernel.config_models import DeferredWorkConfig
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.tool import ToolDefinition
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext


_CHILD_SESSION_PREFIX = "child_"
_NON_WORKSPACE_WRITES = frozenset({"write_artifact", "start_agent", "send_to_agent", "close_agent", "await_results"})


def _posix_parts(value: str, *, absolute: bool) -> tuple[str, ...]:
    if not value or value.startswith("/") != absolute or "\\" in value:
        raise ValueError("使用工作区中的规范 POSIX 路径")
    parts = tuple(value[1:].split("/") if absolute else value.split("/"))
    if any(not part or part in {".", ".."} or part.endswith((".", " ")) or PureWindowsPath(part).is_reserved()
           or any(char in '<>:"|?*' or ord(char) < 32 for char in part) for part in parts):
        raise ValueError("工作区路径包含无效或非规范路径段")
    return parts


class DeferredWorkspace:
    def __init__(self, config: DeferredWorkConfig, journal: DeferredConversationJournal,
                 read_only: Callable[[ParentTaskBinding], bool]) -> None:
        self._root = config.workspace_dir.resolve(strict=True) if config.workspace_dir is not None else None
        if self._root is not None and not self._root.is_dir():
            raise ValueError("子级工作区配置必须引用本地目录")
        self._tool_root = _posix_parts(config.tool_workspace_root, absolute=True) if self._root is not None else ()
        self._writers = config.workspace_writers
        self._scoped_readers = config.workspace_readers
        self._handles = config.workspace_handles
        self._readers = frozenset(config.child_read_tools)
        self._journal = journal
        self._read_only = read_only
        self._active: dict[str, tuple[ChildActivation, Callable[[], bool]]] = {}
        self._lock = Lock()

    def _local_target(self, arguments_path: str, *, allow_relative: bool = False) -> Path:
        root = self._root
        if root is None:
            raise ValueError("部署未绑定可写工作区")
        absolute = arguments_path.startswith("/")
        if not absolute and not allow_relative:
            raise ValueError("写工具必须使用完整的工作区路径")
        parts = _posix_parts(arguments_path, absolute=absolute)
        if absolute:
            prefix = self._tool_root
            if parts[:len(prefix)] != prefix or len(parts) <= len(prefix):
                raise ValueError("路径未指向工作区中的文件")
            parts = parts[len(prefix):]
        target = root.joinpath(*parts)
        resolved = target.resolve()
        if (resolved != target or not resolved.is_relative_to(root) or target.is_dir()
                or any(root.joinpath(*parts[:length]).is_symlink() for length in range(1, len(parts) + 1))):
            raise ValueError("路径必须直接指向工作区中的文件")
        if target.exists() and (not target.is_file() or target.stat().st_nlink != 1):
            raise ValueError("工作区路径不得指向文件别名或特殊文件")
        return target

    @staticmethod
    def _path_key(path: Path) -> str:
        return os.path.normcase(str(path))

    def normalize_paths(self, paths: tuple[str, ...]) -> tuple[str, ...]:
        normalized = tuple(str(self._local_target(path, allow_relative=True)) for path in paths)
        if len(set(self.storage_keys(normalized))) != len(normalized):
            raise ValueError("指定产物路径必须唯一")
        return normalized

    def storage_keys(self, paths: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(self._path_key(Path(path)) for path in paths)

    @contextmanager
    def activate(self, activation: ChildActivation, current_lease: Callable[[], bool]) -> Iterator[None]:
        with self._lock:
            if activation.child_ref in self._active:
                raise RuntimeError("子会话正在处理另一激活")
            self._active[activation.child_ref] = (activation, current_lease)
        try:
            yield
        finally:
            with self._lock:
                del self._active[activation.child_ref]

    def _targets(self, fields: tuple[str, ...], args: object) -> tuple[Path, ...] | None:
        if not fields:
            return None
        payload = args.model_dump(mode="python", by_alias=True) if isinstance(args, BaseModel) else args
        if not isinstance(payload, Mapping):
            return None
        result = []
        for field in fields:
            path = payload.get(field)
            if not isinstance(path, str):
                return None
            try:
                result.append(self._local_target(path))
            except (OSError, RuntimeError, ValueError):
                return None
        return tuple(result)

    def instructions(self, activation: ChildActivation) -> str:
        if self._root is None or not activation.output_paths:
            return ""
        outputs = ["/" + "/".join((*self._tool_root, *Path(path).relative_to(self._root).parts))
                   for path in activation.output_paths]
        guidance = "\n\n授权输出路径（文件参数请用完整路径）: " + ", ".join(outputs)
        if self._handles:
            guidance += f"\n编辑内存文档时，显式传入专属文档句柄 {activation.child_ref}。"
        return guidance

    def _permits_targets(self, activation: ChildActivation, targets: tuple[Path, ...]) -> bool:
        return all(str(path) in activation.output_paths
                   and self._journal.writer_for(activation.parent, self._path_key(path)) == activation.child_ref
                   for path in targets)

    def allows_child(self, activation: ChildActivation, definition: ToolDefinition, args_or_none: object = None) -> bool:
        if definition.group == "bash" or definition.governance.requires_confirmation:
            return False
        remote = definition.binding.remote_name is not None
        handle = self._handles.get(definition.name)
        if definition.governance.business_effect == "read" and handle is None:
            if not remote:
                return definition.name in FILE_READ_CAPABILITIES
            if fields := self._scoped_readers.get(definition.name):
                if args_or_none is None:
                    return bool(activation.output_paths)
                targets = self._targets(fields, args_or_none)
                return targets is not None and self._permits_targets(activation, targets)
            return definition.resource_locator_arg is None and definition.name in self._readers
        if (not remote or (definition.name not in self._writers and handle is None)
                or not activation.output_paths or self._read_only(activation.parent)):
            return False
        matching = tuple(Path(path) for path in activation.output_paths
                         if handle is not None and Path(path).suffix.lower() == handle.suffix.lower())
        if handle is not None and len(matching) != 1:
            return False
        if args_or_none is None:
            return True
        if not self._journal.known_work(activation.parent, activation.activation_ref):
            return False
        if handle is not None:
            payload = (args_or_none.model_dump(mode="python", by_alias=True)
                       if isinstance(args_or_none, BaseModel) else args_or_none)
            if not isinstance(payload, Mapping) or payload.get(handle.argument) != activation.child_ref:
                return False
        targets = self._targets(self._writers[definition.name], args_or_none) if definition.name in self._writers else matching
        return (targets is not None and (not matching or tuple(map(self._path_key, targets)) == tuple(map(self._path_key, matching)))
                and self._permits_targets(activation, targets))

    def authorize(self, definition: ToolDefinition, args: object, context: ToolGatewayContext) -> bool:
        scope = context.execution_scope
        session_id = scope.session_id or ""
        with self._lock:
            active = self._active.get(session_id)
        if active is not None:
            activation, current_lease = active
            return (scope.principal == activation.parent.principal
                    and scope.turn_id == submitted_turn_id(scope.principal, activation.child_ref, activation.id)
                    and datetime.now(UTC) < activation.deadline
                    and current_lease()
                    and self.allows_child(activation, definition, args))
        if session_id.startswith(_CHILD_SESSION_PREFIX):
            return False
        return self.allows_parent(definition)

    def allows_parent(self, definition: ToolDefinition) -> bool:
        if self._root is None:
            return True
        if definition.group == "bash":
            return False
        if definition.name in self._handles:
            return False
        if definition.governance.business_effect == "read":
            return True
        if definition.binding.remote_name is None:
            return definition.name in _NON_WORKSPACE_WRITES
        return False

    def completed_files(self, activation: ChildActivation, trace: InteractionTrace) -> tuple[Path, ...]:
        if (trace.session_id != activation.child_ref or trace.principal != activation.parent.principal
                or trace.turn_id != submitted_turn_id(trace.principal, activation.child_ref, activation.id)):
            return ()
        successful = {(item.action_id, item.capability_id, item.execution_request_digest) for item in trace.inputs
                      if isinstance(item, ActionObservation) and item.status == "succeeded"}
        written: dict[str, Path] = {}
        for dispatch in trace.mcp_write_dispatches:
            if (dispatch.action_id, dispatch.tool_name, dispatch.request_digest) not in successful:
                continue
            record = trace.require_tool_decision(dispatch.origin, dispatch.action_id)
            if record.assistant is None:
                continue
            call = next(call for call in record.assistant.payload["tool_calls"] if call["id"] == dispatch.action_id)
            function = call.get("function")
            if not isinstance(function, dict) or function.get("name") != dispatch.tool_name:
                continue
            args = function.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    continue
            if not isinstance(args, dict) or canonical_digest({"tool_name": dispatch.tool_name, "arguments": args}) != dispatch.request_digest:
                continue
            for path in self._targets(self._writers.get(dispatch.tool_name, ()), args) or ():
                key = self._path_key(path)
                if (str(path) in activation.output_paths and path.is_file()
                        and self._journal.writer_for(activation.parent, key) == activation.child_ref):
                    written[key] = path
        return tuple(written.values())
