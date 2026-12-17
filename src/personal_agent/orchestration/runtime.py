from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager
from functools import partial
from threading import Lock
from typing import TYPE_CHECKING

from personal_agent.agents import AgentGateway
from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.agent_events import (
    AgentEvent,
    AgentExtension,
)
from personal_agent.application.conversation.approvals import (
    ApprovalDecision,
    ApprovalDecisionReceipt,
)
from personal_agent.application.conversation.errors import (
    ConversationInputError,
    ConversationOperationConflict,
    ConversationOperationNotFound,
)
from personal_agent.application.conversation.injected_context import ProducerId
from personal_agent.application.conversation.model_invocations import (
    ModelInvocationOriginals,
    read_model_attempt_wire,
    read_model_request,
    read_model_response,
)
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
from personal_agent.application.conversation.session_model import SessionModels
from personal_agent.application.conversation.workspace_file_tools import (
    WorkspaceFileContribution,
)
from personal_agent.application.workspace.sandbox import (
    SandboxModeChange,
    SandboxModeUnavailable,
    SandboxModeView,
)
from personal_agent.capabilities.contracts.model import ModelRuntime
from personal_agent.capabilities.events import CapabilityEvent, CapabilityEvents
from personal_agent.capabilities.inventory import RuntimeCapabilityInventory
from personal_agent.governance.policy import PolicyEngine
from personal_agent.infra.storage.postgres_tool_governance_store import (
    PostgresToolGovernanceStore,
)
from personal_agent.infra.storage.sqlite_conversation_journal import (
    SqliteInteractionJournal,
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
from personal_agent.orchestration.deferred_host import DeferredHost
from personal_agent.orchestration.loop_inbox import LoopInbox
from personal_agent.orchestration.session_drive import SessionDrive
from personal_agent.orchestration.session_host import SessionHost
from personal_agent.orchestration.session_projection import SessionProjections
from personal_agent.orchestration.workspace_sandbox import WorkspaceSandbox

from .agent_plugin import Agents
from .agent_roles import AgentRoles
from .bash_execution import InstalledBash
from .conversation_tools import SessionContributions
from .delegation import Delegation
from .goal_host import InstalledGoal
from .mcp_bindings import MCPToolSource
from .providers import Deployment, build_container
from personal_agent.governance.tool_registry import ToolRegistry
from .tools_plugin import Tools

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
            authorize_web=partial(self.authorize_entry, source_platform="web"), wake=self._wake_session,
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
        conversation_journal = get(SqliteInteractionJournal)
        self._workspace_sandbox = get(WorkspaceSandbox)
        self.llm = get(ModelRuntime)
        self.session_models = get(SessionModels)
        self._capability_events = get(CapabilityEvents)
        roles = get(AgentRoles)
        for name in (*roles.roots, *roles.children):
            if not isinstance(get(ResourcePolicy, component=name), ResourcePolicy):
                raise TypeError(f"预设 {name} 的资源策略实现不完整")
        gateway = get(AgentGateway) if "delegation" in settings.root_plugins else None
        delegation = get(Delegation) if gateway is not None else None
        goal = get(InstalledGoal)
        bash = get(InstalledBash)
        self._bash_lifecycle = bash.lifecycle
        self._workspace_files = get(WorkspaceFileContribution | None)
        agents = delegation.agents if delegation else None
        jobs = bash.background
        hosts_deferred_work = agents is not None or jobs is not None
        originals = get(ModelInvocationOriginals)
        self.diagnostics = ConversationDiagnostics(
            authorize=self._authorize_diagnostics, read_turn=conversation_journal.get,
            read_revision=conversation_journal.get_revision, session_runs=conversation_journal.session_runs,
            load_request=partial(read_model_request, originals), load_response=partial(read_model_response, originals),
            load_wire=partial(read_model_attempt_wire, originals),
            load_audit=self._tool_governance_store.load_turn_tool_audit, prompts=self._prompts,
        )
        self.agents = get(Agents)
        self._inbox = get(LoopInbox)
        self._session_drive = get(SessionDrive)
        tools = {name: get(Tools, component=name) for name in (*roles.roots, *roles.children)}
        self._tools = tools[roles.default.id]
        self._registries = {name: item.registry for name, item in tools.items()}
        contributions = {name: get(SessionContributions, component=name) for name in tools}
        self._goal_commands = {name: contributions[name].parent.goal_commands for name in roles.roots}
        self._inventory = partial(
            build_runtime_capability_inventory, settings=self.settings, roles=roles, tools=tools,
            gateway=gateway, profiles=delegation.profiles if delegation is not None else {},
            installed={name: item.installed for name, item in contributions.items()},
        )
        self._conversation_journal = conversation_journal
        self._projections = get(SessionProjections)
        self._deferred_host = None
        if host_web_sessions or hosts_deferred_work:
            self._deferred_host = DeferredHost(ready=self._session_drive.ready, advance=self._advance_deferred_session,
                                                agents=agents, start_jobs=jobs.start if jobs is not None else None)
            resources.callback(self._deferred_host.close)
        self._goal_host = goal.bind_host(resources, self._advance_goal)

        # Close admission on every preset before waiting for any one worker.
        for preset in tools.values():
            resources.callback(preset.executor.stop_accepting)

    def close(self) -> None:
        with self._close_lock:
            self._resources.close()

    def startup(self) -> None:
        try:
            if self._deferred_host is not None:
                self._deferred_host.start()
        except BaseException:
            self.close()
            raise

    # ---- tool registry ----

    def tool_registry(self, preset_id: str) -> ToolRegistry:
        """Trusted host extension point. Scope registrations to one installed preset."""
        return self._registries[preset_id]

    def list_tools(self, *, include_internal: bool = False):
        return self._tools.list_tools(include_internal=include_internal)

    def capability_inventory(self) -> RuntimeCapabilityInventory:
        return self._inventory(mcp_sources=(source.status() for source in self._mcp_sources))

    def execute_tool(
        self, name: str, arguments: dict[str, object], *,
        execution_scope: ExecutionScope, source_platform: EntrySource, admin_tool_access: bool = False,
    ):
        self.authorize_entry(execution_scope.principal, source_platform)
        return self._tools.executor.invoke_direct(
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
        try:
            conversation = self.agents.root(principal, kwargs["session_id"], kwargs.pop("preset", None))
            return conversation.respond(principal=principal, source_platform=source_platform, **kwargs)
        finally:
            if source_platform == "web":
                self._wake_session(principal, kwargs["session_id"])

    def _wake_session(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None:
        if self._deferred_host is not None:
            self._deferred_host.wake()
        if self._goal_host is not None:
            self._goal_host.wake(principal, session_id)

    def bind_session_context_producer(self, producer: ProducerId):
        return self._inbox.bind_producer(producer)

    def submit_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, item: SessionInput):
        return self._inbox.submit(principal, session_id, item)

    def stop_web_turn(self, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: TurnId) -> ConversationTurnView:
        self.authorize_entry(principal, "web")
        result = self.agents.root(principal, session_id).stop_web_turn(principal, session_id, turn_id)
        self._wake_session(principal, session_id)
        return result

    def set_plan_mode(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                      command: PlanModeCommand) -> PlanModeSelection:
        self.authorize_entry(principal, "web")
        if command.action == "enter" and self.settings.answer_result.test_mode:
            raise ConversationOperationConflict("当前配置没有可回交规划决定的交互入口")
        result = self._inbox.set_plan_mode(principal, session_id, command)
        if result.target_turn_id is not None and result.state != "refused":
            self._wake_session(principal, session_id)
        return result

    def session_inputs(self, principal: AuthenticatedPrincipal, session_id: SessionId, *, after: int, limit: int):
        return self._inbox.inputs(principal, session_id, after=after, limit=limit)

    def session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str):
        return self._inbox.receipt(principal, session_id, request_id)

    def withdraw_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str):
        return self._inbox.withdraw(principal, session_id, request_id)

    def observe_session(self, principal: AuthenticatedPrincipal, session_id: SessionId, cursor: str | None):
        self.authorize_entry(principal, "web", preflight=True)
        return self._projections.observation.frame(principal, session_id, cursor)

    async def wait_session(self, principal: AuthenticatedPrincipal, session_id: SessionId):
        self.authorize_entry(principal, "web", preflight=True)
        idle = await self._projections.observation.wait(principal, session_id)
        self.authorize_entry(principal, "web", preflight=True)
        return idle

    def read_task_outcome(self, task: ParentTaskBinding, *, at: str | None, after: str | None,
                          limit: int) -> TaskOutcomePage:
        self.authorize_entry(task.principal, "web", preflight=True)
        return self._projections.outcomes.read(task, at=at, after=after, limit=limit)

    def subscribe_session(self, principal: AuthenticatedPrincipal, session_id: SessionId, hint):
        return self._projections.observation.subscribe(principal, session_id, hint)

    def project_session(
        self, principal: AuthenticatedPrincipal, consumers: tuple[SessionConsumer, ...],
        *, selection: EventSelection = EventSelection(),
    ) -> AbstractContextManager[LifecycleReader]:
        return self._projections.reader(principal, consumers, selection=selection)

    def _advance_goal(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> bool:
        self.authorize_entry(principal, "web", preflight=True)
        return self._session_drive.advance(principal, session_id, goal=True)

    def _advance_deferred_session(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> bool:
        advanced = self._session_drive.advance(principal, session_id)
        if self._goal_host is not None:
            self._goal_host.wake(principal, session_id)
        return advanced

    @property
    def session_goal_enabled(self) -> bool:
        return any(service is not None for service in self._goal_commands.values())

    def session_goal(self, session_id: SessionId, *, principal: AuthenticatedPrincipal, command: str | None = None) -> SessionGoalView:
        self.authorize_entry(principal, "web", preflight=command is None)
        if session_id.startswith("child_") or self._goal_host is None:
            raise ConversationOperationNotFound("会话 Goal 不可用")
        service = self._goal_commands[self.agents.binding(principal, session_id).id]
        if service is None:
            raise ConversationOperationNotFound("会话 Goal 不可用")
        if command is None or command.strip().lower() == "/goal":
            return service.get(principal, session_id)
        view = service.command(principal, session_id, command)
        self._goal_host.wake(principal, session_id)
        return view

    @contextmanager
    def observe_live(
        self, principal: AuthenticatedPrincipal, consume: Callable[[AgentEvent | CapabilityEvent], None],
        *, selection: EventSelection = EventSelection(),
    ) -> Iterator[None]:
        """Only the authorized principal's foreground turns are visible to a Web observer."""
        self.authorize_entry(principal, "web", preflight=True)

        def publish(event: AgentEvent | CapabilityEvent) -> None:
            scope = event.scope
            if scope.principal == principal and selection.includes(scope, event.type) and self.agents.visible(scope):
                self.authorize_entry(principal, "web", preflight=True)
                consume(event)

        with (self.agents.observe(publish, owner=consume),
              self._capability_events.observers.bind(publish, owner=consume)):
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
        return tuple(session for session in self.agents.default.list_sessions(principal=principal)
                     if not session.session_id.startswith("child_"))

    def conversation_session_history(
        self, session_id: SessionId, *, principal: AuthenticatedPrincipal,
    ) -> tuple[ObservedTurn, ...]:
        self.authorize_entry(principal, "web", preflight=True)
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("conversation session not found")
        return self._projections.observation.history(principal, session_id)

    def answer_plan_review(self, *, principal: AuthenticatedPrincipal, session_id: SessionId,
                           turn_id: TurnId, request_id: str, vote: PlanReviewVote):
        self.authorize_entry(principal, "web")
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("轮次不存在")
        scope = ExecutionScope(principal=principal, turn_id=turn_id, session_id=session_id)
        result = self._conversation_journal.resolve_plan_review(scope, request_id, vote,
            channel_available=self.agents.root(principal, session_id).channels.question_channel_open(principal, "web"))
        self._wake_session(principal, session_id)
        return result

    def answer_question(self, *, principal: AuthenticatedPrincipal, session_id: SessionId,
                        turn_id: TurnId, request_id: str, answer: str):
        self.authorize_entry(principal, "web")
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("轮次不存在")
        result = self.agents.root(principal, session_id).answer_question(
            principal=principal, session_id=session_id, turn_id=turn_id, request_id=request_id, answer=answer,
        )
        self._wake_session(principal, session_id)
        return result

    def decide_approval(self, *, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: TurnId,
                        request_id: str, command_digest: str, decision: ApprovalDecision) -> ApprovalDecisionReceipt:
        self.authorize_entry(principal, "web")
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("轮次不存在")
        result = self.agents.root(principal, session_id).decide_approval(principal=principal, session_id=session_id, turn_id=turn_id,
            request_id=request_id, command_digest=command_digest, decision=decision)
        self._wake_session(principal, session_id)
        return result

    def session_sandbox_mode(
        self, session_id: SessionId, *, principal: AuthenticatedPrincipal, change: SandboxModeChange | None = None,
    ) -> SandboxModeView:
        self.authorize_entry(principal, "web", preflight=change is None)
        self._conversation_journal.require_session(principal, session_id)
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
        self._conversation_journal.require_session(principal, session_id)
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
