"""Authorize local child tool projections and dispatch against the same live activation."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from threading import Lock
from typing import TYPE_CHECKING

from personal_agent.application.conversation.models import (
    ChildToolPreview,
    ChildToolScope,
    DelegatedTurnSource,
    InteractionTrace,
)
from personal_agent.application.conversation.session_inbox import submitted_turn_id
from personal_agent.plugins.subagent.subagent.contracts import ChildActivation, ChildRole
from personal_agent.kernel.config_models import DeferredWorkConfig
from personal_agent.kernel.contracts.background import LocalMember, ParentTaskBinding
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool import (
    AgentPreset,
    ConversationToolProfile,
    ToolDefinition,
)
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext
from personal_agent.plugins.core.system_prompt.sections import (
    PromptProvider,
    PromptSection,
    PromptVariable,
)
from personal_agent.plugins.core.tools.session_tools import (
    CaptureToolAccess,
    ToolAccess,
)

from .deferred_workspace import DeferredWorkspace
from .plugin_api import SessionContributions
from personal_agent.plugins.subagent.dynamic_role.instructions import ROLE_CONTEXT_TEXT


if TYPE_CHECKING:
    from personal_agent.plugins.core.tools.plugin import DefinitionLookup, Tools

_CHILD_SESSION_PREFIX = "child_"


@dataclass(frozen=True, slots=True)
class _CheckedChild:
    activation: ChildActivation
    parent: InteractionTrace

    def scope(self) -> ChildToolScope:
        source = DelegatedTurnSource(child_session_id=self.activation.child_ref, activation_id=self.activation.id,
                                     parent=self.activation.parent)
        return ChildToolScope(source=source, parent_preset=self.parent.agent_binding)


class DeferredToolAccess:
    def __init__(self, config: DeferredWorkConfig, workspace: DeferredWorkspace,
                 parent_trace: Callable[[ParentTaskBinding], InteractionTrace],
                 tools: Callable[[str], Tools]) -> None:
        self._shared_workspace = config.workspace_dir is not None
        self._workspace = workspace
        self._parent_trace = parent_trace
        self._tools = tools
        self.uses_unscoped_tools = config.workspace_dir is None and config.child_read_tools is None
        self._active: dict[str, tuple[ChildActivation, Callable[[], InteractionTrace | None]]] = {}
        self._lock = Lock()

    def parent_access(self, lookup: DefinitionLookup,
                      local_access: Callable[[InteractionTrace, str], bool | None]) -> CaptureToolAccess | None:
        if not self._shared_workspace:
            return None

        def allowed(trace: InteractionTrace, name: str, _arguments: dict | None) -> bool:
            if (decision := local_access(trace, name)) is not None:
                return decision
            definition = lookup(name)
            return definition is not None and self._workspace.allows_parent(definition)

        return lambda trace: partial(allowed, trace)

    def child_access(self, activation: ChildActivation, checkpoint: Callable[[], InteractionTrace],
                     lookup: DefinitionLookup) -> CaptureToolAccess:
        def capture(_trace: InteractionTrace) -> ToolAccess:
            checked = _CheckedChild(activation, checkpoint())

            def allowed(name: str, arguments: dict | None) -> bool:
                definition = lookup(name)
                return definition is not None and self._allows_child(checked, definition, arguments)

            return allowed

        return capture

    def role_tools(self, parent: ParentTaskBinding, preset: AgentPreset, platform: str,
                   paths: tuple[str, ...] | None = None) -> tuple[str, ...]:
        child = self._tools(preset.id)
        if child.binding != preset:
            raise PermissionError("子会话的基础预设已改变")
        trace = self._parent_trace(parent)
        preview = ChildToolScope(source=ChildToolPreview(parent=parent), parent_preset=trace.agent_binding)
        names = []
        for definition in child.child_candidates(trace, platform):
            if definition.binding.remote_name is None:
                allowed = child.allows_child(preview, definition.name, None)
            elif self.uses_unscoped_tools:
                allowed = definition.binding.server_id is not None and definition.resource_locator_arg is None
            else:
                allowed = self._workspace.candidate_mcp(definition, read_only=bool(trace.execution_restrictions),
                                                       paths=paths)
            if allowed:
                names.append(definition.name)
        return tuple(sorted(names))

    def _allows_child(self, checked: _CheckedChild, definition: ToolDefinition, args: object) -> bool:
        activation, parent = checked.activation, checked.parent
        session = activation.session
        if session.agent_preset is None or (session.role is not None and definition.name not in session.role.tools):
            return False
        child = self._tools(session.agent_preset.id)
        if session.agent_preset != child.binding or not child.child_eligible(parent, definition):
            return False
        if definition.binding.remote_name is None:
            return child.allows_child(checked.scope(), definition.name, args)
        if self.uses_unscoped_tools:
            return definition.binding.server_id is not None and definition.resource_locator_arg is None
        return self._workspace.allows_scoped_mcp(activation, definition, args, read_only=bool(parent.execution_restrictions))

    @contextmanager
    def activate(self, activation: ChildActivation, dispatch_parent: Callable[[], InteractionTrace | None]) -> Iterator[None]:
        with self._lock:
            if activation.child_ref in self._active:
                raise RuntimeError("子会话正在处理另一激活")
            self._active[activation.child_ref] = (activation, dispatch_parent)
        try:
            yield
        finally:
            with self._lock:
                del self._active[activation.child_ref]

    def _current_child(self, scope: ExecutionScope) -> _CheckedChild | None:
        with self._lock:
            active = self._active.get(scope.session_id or "")
        if active is not None:
            activation, dispatch_parent = active
            if (scope.principal == activation.parent.principal
                    and scope.turn_id == submitted_turn_id(scope.principal, activation.child_ref, activation.id)
                    and datetime.now(UTC) < activation.deadline
                    and (parent := dispatch_parent()) is not None):
                return _CheckedChild(activation, parent)
        return None

    def authorize(self, definition: ToolDefinition, args: object, context: ToolGatewayContext, *, preset_id: str) -> bool:
        scope = context.execution_scope
        if (scope.session_id or "").startswith(_CHILD_SESSION_PREFIX):
            checked = self._current_child(scope)
            if checked is None:
                return False
            preset = checked.activation.session.agent_preset
            return preset is not None and preset.id == preset_id and self._allows_child(checked, definition, args)
        if isinstance(context.origin, ModelToolOrigin) and not self._tools(preset_id).permits(definition):
            return False
        return self._workspace.allows_parent(definition)

    def local_member(self, context: ToolGatewayContext,
                    parent_for: Callable[[ExecutionScope], ParentTaskBinding]) -> LocalMember:
        if not isinstance(context.origin, ModelToolOrigin):
            raise PermissionError("团队操作需要 Conversation 模型动作")
        scope = context.execution_scope
        if (scope.session_id or "").startswith(_CHILD_SESSION_PREFIX):
            checked = self._current_child(scope)
            if checked is None:
                raise PermissionError("当前子会话没有有效的执行授权")
            return LocalMember(checked.activation.parent, checked.activation.child_ref)
        root = parent_for(scope)
        return LocalMember(root, root.session_id)

    def cancellation(self, name: str, scope: ExecutionScope) -> Callable[[], bool] | None:
        if not (scope.session_id or "").startswith(_CHILD_SESSION_PREFIX):
            return None

        def cancelled() -> bool:
            checked = self._current_child(scope)
            if checked is None:
                return True
            activation = checked.activation
            preset = activation.session.agent_preset
            return preset is None or not self._tools(preset.id).allows_child(checked.scope(), name, None)

        return cancelled


def specialize_child(base: SessionContributions, role: ChildRole) -> SessionContributions:
    """Build a request-local view. Parent-authored text stays in user context."""
    binding = base.binding
    narrowed = binding.model_copy(update={
        "tools": binding.tools.restrict(ConversationToolProfile(allow=role.tools)),
        "config_digest": canonical_digest((binding.config_digest, role.model_dump(mode="json"))),
    })
    spec = ROLE_CONTEXT_TEXT
    persona = PromptVariable("persona", json.dumps(role.persona, ensure_ascii=False))
    provider = PromptProvider((PromptSection(spec, "context", variables=(persona,)),))
    return replace(base, binding=narrowed, prompt_providers=(*base.prompt_providers, provider))
