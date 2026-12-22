from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager
from functools import partial
from threading import Lock
from typing import TYPE_CHECKING

from personal_agent.agents import AgentGateway
from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.approvals import (
    ApprovalDecision,
    ApprovalDecisionReceipt,
)
from personal_agent.application.conversation.errors import (
    ConversationInputError,
    ConversationOperationNotFound,
)
from personal_agent.application.conversation.injected_context import ProducerId
from personal_agent.application.conversation.models import (
    ConversationSessionSummary,
    ConversationTurnView,
)
from personal_agent.application.conversation.observation.diagnostics import (
    ConversationDiagnostics,
)
from personal_agent.application.conversation.observation.lifecycle_reader import (
    LifecycleReader,
)
from personal_agent.application.conversation.observation.session_observation import (
    ObservedTurn,
)
from personal_agent.application.conversation.observation.task_outcome import (
    TaskOutcomePage,
)
from personal_agent.application.conversation.plan_mode import (
    PlanModeCommand,
    PlanModeSelection,
    PlanReviewVote,
)
from personal_agent.application.conversation.resource_policy import ResourcePolicy
from personal_agent.application.conversation.session_events import SessionConsumer
from personal_agent.application.conversation.session_goal import (
    SessionGoalView,
    is_goal_command,
)
from personal_agent.application.conversation.session_inbox import SessionInput
from personal_agent.application.conversation.workspace_file_tools import (
    WorkspaceFileContribution,
)
from personal_agent.application.workspace.sandbox import (
    SandboxModeChange,
    SandboxModeUnavailable,
    SandboxModeView,
)
from personal_agent.capabilities.contracts.model import ModelRuntime
from personal_agent.capabilities.inventory import RuntimeCapabilityInventory
from personal_agent.governance.policy import PolicyEngine
from personal_agent.governance.tool_registry import ToolRegistry
from personal_agent.infra.storage.postgres_tool_governance_store import (
    PostgresToolGovernanceStore,
)
from personal_agent.infra.workspace.directories import WorkspaceUnavailable
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.policy import (
    EntryPolicyDenied,
    EntrySource,
    PolicyDecision,
    PolicyDecisionEvent,
    PolicyInput,
)
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
    SessionId,
    TurnId,
)
from personal_agent.kernel.langsmith_tracing import configure_langsmith_environment
from personal_agent.kernel.observability import PolicyDecisionRecorder
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import create_prompt_catalog
from personal_agent.kernel.subscriptions import EventSelection
from personal_agent.orchestration.capability_inventory import (
    build_runtime_capability_inventory,
)
from personal_agent.orchestration.session_host import SessionHost
from personal_agent.orchestration.workspace_sandbox import WorkspaceSandbox
from personal_agent.plugins.core.agent.events import (
    AgentExtension,
)
from personal_agent.plugins.core.agent.plugin import AgentHistory, Agents, LiveEvent
from personal_agent.plugins.core.agent_loop.host.coordinator import AgentLoop
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData
from personal_agent.plugins.core.session_data.model_invocations import (
    ModelInvocationOriginals,
    read_model_attempt_wire,
    read_model_request,
    read_model_response,
)
from personal_agent.plugins.core.session_store.store import SessionStore
from personal_agent.plugins.core.system_prompt.assembly import SystemPrompt
from personal_agent.plugins.core.tools.plugin import ToolHost
from personal_agent.plugins.execution.bash import InstalledBash
from personal_agent.plugins.mcp.client.source import MCPToolSource
from personal_agent.plugins.llm.llm.session_model import SessionModels
from .session_views import WebSessionViews
from personal_agent.plugins.session.session_projection.registry import (
    ProjectionRegistry,
)
from personal_agent.plugins.subagent.subagent.runtime import SubagentRuntime
from personal_agent.plugins.subagent.subagent.scheduler import SubagentScheduler

from .agent_roles import AgentRoles
from .providers import Deployment, build_container

if TYPE_CHECKING:
    from personal_agent.application.conversation.skills import WebAccount

logger = logging.getLogger(__name__)


class AgentRuntime:
    """Composition root for conversation and domain application services."""

    def __init__(
        self,
        settings: Settings,
        *, prompts: PromptCatalog | None = None,
        web_account: "WebAccount | None" = None,
        host_web_sessions: bool = False,
    ) -> None:
        with ExitStack() as resources:
            self._compose(resources, settings, prompts, web_account, host_web_sessions)
            self._resources = resources.pop_all()
        self._close_lock = Lock()

    def _compose(
        self, resources: ExitStack, settings: Settings, prompts: PromptCatalog | None,
        web_account: WebAccount | None, host_web_sessions: bool,
    ) -> None:
        if not settings.postgres_url:
            raise ValueError(
                "PERSONAL_AGENT_POSTGRES_URL is required for business persistence."
            )
        self.settings = settings
        self._prompts = prompts if prompts is not None else create_prompt_catalog(settings.prompt_language)
        configure_langsmith_environment(settings.langsmith)

        def entry_allowed(principal: AuthenticatedPrincipal, platform: str) -> bool:
            return self._entry_policy_decision(principal, platform).allowed

        host = SessionHost(
            entry_allowed=entry_allowed, preflight_web=partial(self.authorize_entry, source_platform="web", preflight=True),
            authorize_web=partial(self.authorize_entry, source_platform="web"),
        )
        deployment = Deployment(host_web_sessions, web_account, host)
        # A plugin can be resolved after a worker that will use it. Stop dispatch before DI teardown.
        workers = ExitStack()
        container = build_container(settings, self._prompts, deployment, workers)
        resources.callback(container.close)
        resources.enter_context(workers)
        get = container.get
        self._mcp_sources = get(tuple[MCPToolSource, ...])
        self._policy_engine = get(PolicyEngine)
        self._tool_governance_store = get(PostgresToolGovernanceStore)
        self._policy_decisions = get(PolicyDecisionRecorder)
        self.artifact_service = get(ArtifactService)
        self._history = get(ReadonlySessionData)
        self._workspace_sandbox = get(WorkspaceSandbox)
        self.llm = get(ModelRuntime)
        self.session_models = get(SessionModels)
        roles = get(AgentRoles)
        for name in (*roles.roots, *roles.children):
            if not isinstance(get(ResourcePolicy, component=name), ResourcePolicy):
                raise TypeError(f"预设 {name} 的资源策略实现不完整")
        gateway = get(AgentGateway) if "delegation" in settings.root_plugins else None
        self.subagents = get(SubagentRuntime) if gateway is not None else None
        bash = get(InstalledBash)
        self._bash_lifecycle = bash.lifecycle
        self._workspace_files = get(WorkspaceFileContribution | None)
        scheduler = get(SubagentScheduler | None) if self.subagents is not None else None
        jobs = bash.background
        originals = get(ModelInvocationOriginals)
        self.diagnostics = ConversationDiagnostics(
            authorize=self._authorize_diagnostics, read_turn=self._history.get,
            read_revision=self._history.get_revision, session_runs=self._history.session_runs,
            load_request=partial(read_model_request, originals), load_response=partial(read_model_response, originals),
            load_wire=partial(read_model_attempt_wire, originals),
            load_audit=self._tool_governance_store.load_turn_tool_audit, prompts=self._prompts,
        )
        self.system_prompt = get(SystemPrompt)
        self.sessions = get(SessionStore)
        self.agents = get(Agents)
        self.agent_loop = get(AgentLoop)
        self._tools = get(ToolHost)
        self._inventory = partial(
            build_runtime_capability_inventory, settings=self.settings, roles=roles, tools=self._tools.presets,
            gateway=gateway, profiles=self.subagents.profiles if self.subagents is not None else {},
        )
        self.session_projections = get(ProjectionRegistry)
        self._views = get(WebSessionViews)
        self._agent_history = get(AgentHistory)
        resources.enter_context(self.agent_loop.host(
            web_sessions=host_web_sessions, pump_agents=scheduler.pump if scheduler is not None else None,
            start_jobs=jobs.start if jobs is not None else None,
        ))

        resources.callback(self._tools.stop_accepting)

    def close(self) -> None:
        with self._close_lock:
            self._resources.close()

    def startup(self) -> None:
        try:
            self.agent_loop.startup()
        except BaseException:
            self.close()
            raise

    # ---- tool registry ----

    def tool_registry(self, preset_id: str) -> ToolRegistry:
        """Trusted host extension point. Scope registrations to one installed preset."""
        return self._tools.registry(preset_id)

    def list_tools(self, *, include_internal: bool = False):
        return self._tools.list_tools(include_internal=include_internal)

    def capability_inventory(self) -> RuntimeCapabilityInventory:
        return self._inventory(mcp_sources=(source.status() for source in self._mcp_sources))

    def execute_tool(
        self, name: str, arguments: dict[str, object], *,
        execution_scope: ExecutionScope, source_platform: EntrySource, admin_tool_access: bool = False,
    ):
        self.authorize_entry(execution_scope.principal, source_platform)
        return self._tools.invoke_direct(
            name,
            arguments,
            execution_scope=execution_scope,
            source_platform=source_platform,
            admin_tool_access=admin_tool_access,
        )

    # ---- tool audit query API (P1) ----

    def query_tool_audit(self, **filters):
        return self._tool_governance_store.query_audit_events(**filters)

    def query_policy_decisions(self, **filters):
        return self._tool_governance_store.query_policy_decisions(**filters)

    def trace_tool_call(self, idempotency_key: str, *, reveal: bool = False):
        return self._tool_governance_store.trace_idempotency(
            idempotency_key, reveal=reveal
        )

    def audit_metrics(self, *, window_hours: int = 24):
        return self._tool_governance_store.audit_metrics(window_hours=window_hours)

    def authorize_entry(
        self, principal: AuthenticatedPrincipal, source_platform: EntrySource, *, preflight: bool = False
    ) -> None:
        decision = self._entry_policy_decision(principal, source_platform)
        if not preflight or not decision.allowed:
            self._policy_decisions.record(PolicyDecisionEvent(
                action="entry_access", effect=decision.effect, rule=decision.rule,
                reason=decision.reason, user_id=principal.principal_id,
                source_platform=source_platform, permission_scope="agent:entry", execution_mode="entry",
            ))
        if not decision.allowed:
            raise EntryPolicyDenied(decision.reason)

    def _entry_policy_decision(self, principal: AuthenticatedPrincipal, source_platform: EntrySource) -> PolicyDecision:
        return self._policy_engine.evaluate(PolicyInput(
            action="entry_access", principal=principal, source_platform=source_platform,
            execution_mode="entry", permission_scope="agent:entry",
        ))

    def converse(self, *, principal: AuthenticatedPrincipal, source_platform: EntrySource, **kwargs):
        if kwargs.get("session_id", "").startswith("child_"):
            raise PermissionError("Child sessions are only accessible through their direct parent")
        self.authorize_entry(principal, source_platform)
        message = kwargs.get("message")
        if message is not None and (source_platform == "web" or is_goal_command(message.content)):
            raise ConversationInputError("请使用会话输入入口或 Web Goal 命令入口。")
        preset = kwargs.pop("preset", None)
        if source_platform == "web":
            with self.agent_loop.inbox.resume(principal, kwargs["session_id"], preset) as conversation:
                return conversation.respond(principal=principal, source_platform=source_platform, **kwargs)
        conversation = self.agents.root(principal, kwargs["session_id"], preset)
        return conversation.respond(principal=principal, source_platform=source_platform, **kwargs)

    def bind_session_context_producer(self, producer: ProducerId):
        return self.agent_loop.inbox.bind_producer(producer)

    def submit_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, item: SessionInput):
        return self.agent_loop.inbox.submit(principal, session_id, item)

    def stop_web_turn(self, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: TurnId) -> ConversationTurnView:
        return self.agent_loop.inbox.stop(principal, session_id, turn_id)

    def set_plan_mode(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                      command: PlanModeCommand) -> PlanModeSelection:
        return self.agent_loop.inbox.set_plan_mode(principal, session_id, command)

    def session_inputs(self, principal: AuthenticatedPrincipal, session_id: SessionId, *, after: int, limit: int):
        return self.agent_loop.inbox.inputs(principal, session_id, after=after, limit=limit)

    def session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str):
        return self.agent_loop.inbox.receipt(principal, session_id, request_id)

    def withdraw_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str):
        return self.agent_loop.inbox.withdraw(principal, session_id, request_id)

    def observe_session(self, principal: AuthenticatedPrincipal, session_id: SessionId, cursor: str | None):
        self.authorize_entry(principal, "web", preflight=True)
        return self._views.observation.frame(principal, session_id, cursor)

    async def wait_session(self, principal: AuthenticatedPrincipal, session_id: SessionId):
        self.authorize_entry(principal, "web", preflight=True)
        idle = await self._views.observation.wait(principal, session_id)
        self.authorize_entry(principal, "web", preflight=True)
        return idle

    def read_task_outcome(self, task: ParentTaskBinding, *, at: str | None, after: str | None,
                          limit: int) -> TaskOutcomePage:
        self.authorize_entry(task.principal, "web", preflight=True)
        return self._views.outcomes.read(task, at=at, after=after, limit=limit)

    def subscribe_session(self, principal: AuthenticatedPrincipal, session_id: SessionId, hint):
        return self._views.observation.subscribe(principal, session_id, hint)

    def project_session(
        self, principal: AuthenticatedPrincipal, consumers: tuple[SessionConsumer, ...],
        *, selection: EventSelection = EventSelection(),
    ) -> AbstractContextManager[LifecycleReader]:
        return self._agent_history.reader(principal, consumers, selection=selection)

    @property
    def session_goal_enabled(self) -> bool:
        return self.agent_loop.inbox.goal_enabled

    def session_goal(self, session_id: SessionId, *, principal: AuthenticatedPrincipal, command: str | None = None) -> SessionGoalView:
        return self.agent_loop.inbox.session_goal(principal, session_id, command)

    @contextmanager
    def observe_live(
        self, principal: AuthenticatedPrincipal, consume: Callable[[LiveEvent], None],
        *, selection: EventSelection = EventSelection(),
    ) -> Iterator[None]:
        """Only the authorized principal's foreground turns are visible to a Web observer."""
        self.authorize_entry(principal, "web", preflight=True)

        def publish(event: LiveEvent) -> None:
            self.authorize_entry(principal, "web", preflight=True)
            consume(event)

        with self.agents.observe_web(principal, publish, selection=selection, owner=consume):
            yield

    def bind_agent_extension(
        self, extension: AgentExtension, *, selection: EventSelection = EventSelection(),
    ) -> AbstractContextManager[None]:
        return self.agents.bind(extension, selection)

    def conversation_trace(self, turn_id: str, *, principal):
        trace = self.agents.default.trace(
            turn_id,
            principal=principal,
        )
        return trace if trace is not None and not trace.session_id.startswith("child_") else None

    def _authorize_diagnostics(self, principal: AuthenticatedPrincipal) -> None:
        decision = self._entry_policy_decision(principal, "web")
        if not decision.allowed:
            raise EntryPolicyDenied(decision.reason)

    def list_conversation_sessions(
        self, *, principal: AuthenticatedPrincipal,
    ) -> tuple[ConversationSessionSummary, ...]:
        self.authorize_entry(principal, "web", preflight=True)
        return tuple(session for session in self._history.list_sessions(principal=principal)
                     if not session.session_id.startswith("child_"))

    def conversation_session_history(
        self, session_id: SessionId, *, principal: AuthenticatedPrincipal,
    ) -> tuple[ObservedTurn, ...]:
        self.authorize_entry(principal, "web", preflight=True)
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("conversation session not found")
        return self._views.observation.history(principal, session_id)

    def answer_plan_review(self, *, principal: AuthenticatedPrincipal, session_id: SessionId,
                           turn_id: TurnId, request_id: str, vote: PlanReviewVote):
        return self.agent_loop.inbox.answer_plan_review(principal, session_id, turn_id, request_id, vote)

    def answer_question(self, *, principal: AuthenticatedPrincipal, session_id: SessionId,
                        turn_id: TurnId, request_id: str, answer: str):
        return self.agent_loop.inbox.answer_question(principal, session_id, turn_id, request_id, answer)

    def decide_approval(self, *, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: TurnId,
                        request_id: str, command_digest: str, decision: ApprovalDecision) -> ApprovalDecisionReceipt:
        return self.agent_loop.inbox.decide_approval(
            principal, session_id, turn_id, request_id, command_digest, decision,
        )

    def session_sandbox_mode(
        self, session_id: SessionId, *, principal: AuthenticatedPrincipal, change: SandboxModeChange | None = None,
    ) -> SandboxModeView:
        self.authorize_entry(principal, "web", preflight=change is None)
        self._history.require_session(principal, session_id)
        policies = self._workspace_sandbox.policies
        view = policies.view(principal, session_id)
        if view is None or session_id.startswith("child_"):
            raise ConversationOperationNotFound("该会话未绑定沙箱")
        if change is None:
            return view
        return policies.change(principal, session_id, change,
                               stop_idle_work=lambda: self._bash_lifecycle.retire_session(principal, session_id))

    def close_task_workspace(self, session_id: SessionId, *, principal: AuthenticatedPrincipal) -> None:
        self.authorize_entry(principal, "web")
        self._history.require_session(principal, session_id)
        sandbox = self._workspace_sandbox
        binding = sandbox.policies.binding_for(principal, session_id)
        task = sandbox.directories.task(binding) if binding is not None else None
        if session_id.startswith("child_") or task is None or self._workspace_files is None:
            raise ConversationOperationNotFound("该会话未绑定任务盘")
        with sandbox.policies.exclusive(principal, session_id):
            self._bash_lifecycle.retire_session(principal, session_id)
            try:
                task.close(self._workspace_files.forget_workspace)
            except WorkspaceUnavailable as error:
                raise SandboxModeUnavailable(str(error)) from error

    # ---- digest / intent (formerly RuntimeEntryMixin) ----

    # ---- admin / maintenance (formerly RuntimeAdminMixin) ----

    def health(self) -> dict[str, object]:
        return {"status": "ok"}


__all__ = ["AgentRuntime"]
