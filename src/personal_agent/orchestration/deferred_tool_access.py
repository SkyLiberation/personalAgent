"""Authorize local child tool projections and dispatch against the same live activation."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from threading import Lock

from personal_agent.application.conversation.models import DelegatedTurnSource, InteractionTrace
from personal_agent.application.conversation.session_inbox import submitted_turn_id
from personal_agent.application.conversation.session_tools import ToolAccess
from personal_agent.application.conversation.tool_admission import turn_allows_tool
from personal_agent.application.delegation import ChildActivation
from personal_agent.application.team_board import TeamMember
from personal_agent.kernel.config_models import DeferredWorkConfig
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool import ConversationToolProfile, ToolDefinition
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext

from .conversation_tools import ChildGrant
from .deferred_workspace import DeferredWorkspace

_CHILD_SESSION_PREFIX = "child_"
DefinitionLookup = Callable[[str], ToolDefinition | None]


class DeferredToolAccess:
    def __init__(self, config: DeferredWorkConfig, workspace: DeferredWorkspace,
                 parent_trace: Callable[[ParentTaskBinding], InteractionTrace],
                 local_grant: ChildGrant, *,
                 root_profile: ConversationToolProfile) -> None:
        self._shared_workspace = config.workspace_dir is not None
        self._workspace = workspace
        self._parent_trace = parent_trace
        self._local_grant = local_grant
        self._root_profile = root_profile
        self.team_enabled = config.local_agents and root_profile.enables("agent_teams")
        self.uses_unscoped_tools = config.workspace_dir is None and config.child_read_tools is None
        self._active: dict[str, tuple[ChildActivation, Callable[[], bool]]] = {}
        self._lock = Lock()

    def parent_access(self, lookup: DefinitionLookup,
                      local_access: Callable[[InteractionTrace, str], bool | None]) -> ToolAccess | None:
        if not self._shared_workspace:
            return None

        def allowed(trace: InteractionTrace, name: str, _arguments: dict | None) -> bool:
            if (decision := local_access(trace, name)) is not None:
                return decision
            definition = lookup(name)
            return definition is not None and self._workspace.allows_parent(definition)

        return allowed

    def child_access(self, activation: ChildActivation, checkpoint: Callable[[InteractionTrace | None], None],
                     lookup: DefinitionLookup) -> ToolAccess:
        def allowed(trace: InteractionTrace, name: str, arguments: dict | None) -> bool:
            checkpoint(trace)
            definition = lookup(name)
            return definition is not None and self.allows_child(activation, definition, arguments)

        return allowed

    def child_profile(self, activation: ChildActivation) -> ConversationToolProfile:
        preset = activation.session.agent_preset
        return preset.tools if preset is not None else self._root_profile

    def allows_child(self, activation: ChildActivation, definition: ToolDefinition, args: object = None) -> bool:
        if not self.child_profile(activation).allows(definition.name, definition.group):
            return False
        governance = definition.governance
        if governance.requires_confirmation or governance.exposure != "public_agent":
            return False
        parent = self._parent_trace(activation.parent)
        if not turn_allows_tool(parent, definition.name,
                                read_only=governance.business_effect == "read", planning_safe=governance.planning_safe):
            return False
        if definition.binding.remote_name is None:
            source = self._source(activation)
            return self._local_grant(source, definition.name, args)
        if self.uses_unscoped_tools:
            return definition.binding.server_id is not None and definition.resource_locator_arg is None
        return self._workspace.allows_scoped_mcp(activation, definition, args, read_only=bool(parent.execution_restrictions))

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

    @staticmethod
    def _source(activation: ChildActivation) -> DelegatedTurnSource:
        return DelegatedTurnSource(child_session_id=activation.child_ref, activation_id=activation.id,
                                   parent=activation.parent)

    def _current_activation(self, scope: ExecutionScope) -> ChildActivation | None:
        with self._lock:
            active = self._active.get(scope.session_id or "")
        if active is not None:
            activation, current_lease = active
            if (scope.principal == activation.parent.principal
                    and scope.turn_id == submitted_turn_id(scope.principal, activation.child_ref, activation.id)
                    and datetime.now(UTC) < activation.deadline
                    and current_lease()):
                return activation
        return None

    def authorize(self, definition: ToolDefinition, args: object, context: ToolGatewayContext) -> bool:
        scope = context.execution_scope
        if (scope.session_id or "").startswith(_CHILD_SESSION_PREFIX):
            activation = self._current_activation(scope)
            return activation is not None and self.allows_child(activation, definition, args)
        if isinstance(context.origin, ModelToolOrigin) and not self._root_profile.allows(definition.name, definition.group):
            return False
        return self._workspace.allows_parent(definition)

    def team_member(self, context: ToolGatewayContext,
                    parent_for: Callable[[ExecutionScope], ParentTaskBinding]) -> TeamMember:
        if not isinstance(context.origin, ModelToolOrigin):
            raise PermissionError("团队操作需要 Conversation 模型动作")
        scope = context.execution_scope
        if (scope.session_id or "").startswith(_CHILD_SESSION_PREFIX):
            activation = self._current_activation(scope)
            if activation is None:
                raise PermissionError("当前子会话没有有效的执行授权")
            return TeamMember(activation.parent, activation.child_ref)
        root = parent_for(scope)
        return TeamMember(root, root.session_id)

    def cancellation(self, name: str, scope: ExecutionScope) -> Callable[[], bool] | None:
        if not (scope.session_id or "").startswith(_CHILD_SESSION_PREFIX):
            return None

        def cancelled() -> bool:
            activation = self._current_activation(scope)
            return activation is None or not self._local_grant(self._source(activation), name, None)

        return cancelled
