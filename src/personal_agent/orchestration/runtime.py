from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager
from functools import partial
from typing import TYPE_CHECKING

from personal_agent.agents import AgentGateway
from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation import ConversationService
from personal_agent.application.conversation.agent_events import AgentEvent, AgentExtension
from personal_agent.application.conversation.approvals import ApprovalDecision, ApprovalDecisionReceipt
from personal_agent.application.conversation.errors import (
    ConversationInputError,
    ConversationOperationConflict,
    ConversationOperationNotFound,
)
from personal_agent.application.conversation.injected_context import (
    TEAM_PRODUCER,
    ContextFact,
    InjectedContext,
    ProducerId,
)
from personal_agent.application.conversation.model_invocations import (
    read_model_attempt_wire,
    read_model_request,
    read_model_response,
)
from personal_agent.application.conversation.models import ConversationSessionSummary, ConversationTurnView
from personal_agent.application.conversation.observation.diagnostics import ConversationDiagnostics
from personal_agent.application.conversation.observation.lifecycle_reader import LifecycleReader
from personal_agent.application.conversation.observation.session_observation import (
    ObservedTurn,
    SessionObservation,
    project_observed_turn,
)
from personal_agent.application.conversation.observation.task_outcome import TaskOutcomePage, TaskOutcomes
from personal_agent.application.conversation.plan_mode import PlanModeCommand, PlanModeSelection, PlanReviewVote
from personal_agent.application.conversation.session_events import SessionConsumer
from personal_agent.application.conversation.session_goal import SessionGoalView, is_goal_command
from personal_agent.application.conversation.session_inbox import SessionInput
from personal_agent.application.conversation.session_model import SessionModels
from personal_agent.application.conversation.todo_tools import todo_for_turn
from personal_agent.application.conversation.workspace_file_tools import WorkspaceFileContribution
from personal_agent.application.workspace.sandbox import SandboxModeChange, SandboxModeUnavailable, SandboxModeView
from personal_agent.capabilities.events import CapabilityEvent, CapabilityEvents
from personal_agent.capabilities.inventory import A2AAssemblyDefinition
from personal_agent.governance import ToolExecutor
from personal_agent.governance.policy import PolicyEngine
from personal_agent.infra.session_model_catalog import DeployedSessionModelCatalog
from personal_agent.infra.storage.model_invocation_originals import FileModelInvocationOriginals
from personal_agent.infra.storage.postgres_tool_governance_store import PostgresToolGovernanceStore
from personal_agent.infra.storage.sqlite_conversation_journal import SqliteInteractionJournal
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
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope, SessionId, TurnId
from personal_agent.kernel.langsmith_tracing import configure_langsmith_environment
from personal_agent.kernel.observability import PolicyDecisionRecorder
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import create_prompt_catalog
from personal_agent.kernel.subscriptions import EventSelection
from personal_agent.orchestration.capability_inventory import build_runtime_capability_inventory
from personal_agent.orchestration.deferred_host import DeferredHost
from personal_agent.orchestration.session_drive import SessionDrive
from personal_agent.orchestration.workspace_sandbox import WorkspaceSandbox

from .bash_execution import InstalledBash
from .delegation import Delegation
from .goal_host import InstalledGoal
from .mcp_bindings import MCPToolSource
from .providers import Deployment, build_container

if TYPE_CHECKING:
    from personal_agent.application.conversation.skills import SkillCatalog

logger = logging.getLogger(__name__)


class AgentRuntime:
    """Composition root for conversation and domain application services."""

    def __init__(
        self,
        settings: Settings,
        *, prompts: PromptCatalog | None = None,
        skill_catalog: "SkillCatalog | None" = None,
        host_web_sessions: bool = False,
    ) -> None:
        with ExitStack() as resources:
            self._compose(resources, settings, prompts, skill_catalog, host_web_sessions)
            self._resources = resources.pop_all()

    def _compose(
        self, resources: ExitStack, settings: Settings, prompts: PromptCatalog | None,
        skill_catalog: SkillCatalog | None, host_web_sessions: bool,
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

        deployment = Deployment(host_web_sessions, skill_catalog, entry_allowed)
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
        self.session_models = SessionModels(conversation_journal, get(DeployedSessionModelCatalog),
                                            partial(self.authorize_entry, source_platform="web", preflight=True))
        self._capability_events = get(CapabilityEvents)
        self._tool_executor = get(ToolExecutor)
        self._agent_gateway = get(AgentGateway)
        goal = get(InstalledGoal)
        self._session_goals = goal.service
        bash = get(InstalledBash)
        self._bash_lifecycle = bash.lifecycle
        self._workspace_files = get(WorkspaceFileContribution | None)
        delegation = get(Delegation)
        agents, self._local_child_profile = delegation.agents, delegation.local_profile
        jobs = bash.background
        hosts_deferred_work = agents is not None or jobs is not None
        model_originals = get(FileModelInvocationOriginals)
        self.diagnostics = ConversationDiagnostics(
            authorize=self._authorize_diagnostics, read_turn=conversation_journal.get,
            read_revision=conversation_journal.get_revision, session_runs=conversation_journal.session_runs,
            load_request=partial(read_model_request, model_originals),
            load_response=partial(read_model_response, model_originals),
            load_wire=partial(read_model_attempt_wire, model_originals),
            load_audit=self._tool_governance_store.load_turn_tool_audit, prompts=self._prompts,
        )
        self._conversation_service = get(ConversationService)
        self._conversation_journal = conversation_journal
        project = partial(
            project_observed_turn, read_artifact=self.artifact_service.resource_item,
            read_todo=partial(todo_for_turn, journal=conversation_journal),
        )
        cursors = conversation_journal.observation.cursors
        self._session_observation = SessionObservation(conversation_journal.observation, cursors=cursors, project=project)
        self._task_outcomes = TaskOutcomes(conversation_journal.task_outcomes, cursors, project)
        self._session_drive = SessionDrive(conversation_journal, self._conversation_service, self.artifact_service,
            self._session_goals, entry_allowed=entry_allowed)
        self._deferred_host = None
        if host_web_sessions or hosts_deferred_work:
            self._deferred_host = DeferredHost(ready=self._session_drive.ready, advance=self._advance_deferred_session,
                                                agents=agents, start_jobs=jobs.start if jobs is not None else None)
            resources.callback(self._deferred_host.close)
        self._goal_host = goal.bind_host(resources, self._advance_goal)

    def close(self) -> None:
        self._resources.close()

    def startup(self) -> None:
        try:
            if self._deferred_host is not None:
                self._deferred_host.start()
        except BaseException:
            self.close()
            raise

    # ---- tool registry ----

    def list_tools(self, *, include_internal: bool = False):
        if include_internal:
            return self._tool_executor.list_definitions()
        return tuple(
            tool for tool in self._tool_executor.list_definitions(exposures={"public_agent", "scoped_agent", "admin"})
            if not tool.conversation_only
        )

    def capability_inventory(self):
        snapshot = self._tool_executor.inventory_snapshot()
        agent_profiles = self._agent_gateway.profiles()
        if self._local_child_profile is not None:
            agent_profiles = (self._local_child_profile, *agent_profiles)
        return build_runtime_capability_inventory(
            tools=snapshot.adapters,
            definitions=snapshot.definitions,
            mcp_config=self.settings.mcp,
            mcp_sources=(source.status() for source in self._mcp_sources),
            agent_profiles=agent_profiles,
            a2a_assembly=(
                A2AAssemblyDefinition(
                    agent_id="gpt_researcher",
                    implementation_present=True,
                    configuration_state=(
                        "enabled"
                        if self.settings.gpt_researcher_a2a.enabled
                        else "disabled"
                    ),
                ),
            ),
        )

    def execute_tool(
        self, name: str, arguments: dict[str, object], *,
        execution_scope: ExecutionScope, source_platform: EntrySource, admin_tool_access: bool = False,
    ):
        self.authorize_entry(execution_scope.principal, source_platform)
        return self._tool_executor.invoke_direct(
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
            return self._conversation_service.respond(principal=principal, source_platform=source_platform, **kwargs)
        finally:
            if source_platform == "web":
                self._wake_session(principal, kwargs["session_id"])

    def _wake_session(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None:
        if self._deferred_host is not None:
            self._deferred_host.wake()
        if self._goal_host is not None:
            self._goal_host.wake(principal, session_id)

    def bind_session_context_producer(self, producer: ProducerId):
        """Give a trusted host component a writer with a fixed source identity."""
        if producer == TEAM_PRODUCER:
            raise ValueError("团队消息来源由会话运行时保留")
        def inject(principal: AuthenticatedPrincipal, session_id: SessionId, fact: ContextFact):
            self.authorize_entry(principal, "web")
            if session_id.startswith("child_"):
                raise ConversationOperationNotFound("会话不存在")
            return self._conversation_journal.inject_context(principal, session_id,
                InjectedContext(producer=producer, **fact.model_dump()),
                goal_session_exists=self._session_drive.has_goal(principal, session_id))
        return inject

    def submit_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, item: SessionInput):
        self.authorize_entry(principal, "web")
        receipt = self._session_drive.submit(principal, session_id, item)
        if receipt.state == "queued":
            self._wake_session(principal, session_id)
        return receipt

    def stop_web_turn(self, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: TurnId) -> ConversationTurnView:
        self.authorize_entry(principal, "web")
        result = self._conversation_service.stop_web_turn(principal, session_id, turn_id)
        self._wake_session(principal, session_id)
        return result

    def set_plan_mode(self, principal: AuthenticatedPrincipal, session_id: SessionId,
                      command: PlanModeCommand) -> PlanModeSelection:
        self.authorize_entry(principal, "web")
        if command.action == "enter" and self.settings.answer_result.test_mode:
            raise ConversationOperationConflict("当前配置没有可回交规划决定的交互入口")
        result = self._session_drive.set_plan_mode(principal, session_id, command)
        if result.target_turn_id is not None and result.state != "refused":
            self._wake_session(principal, session_id)
        return result

    def session_inputs(self, principal: AuthenticatedPrincipal, session_id: SessionId, *, after: int, limit: int):
        self.authorize_entry(principal, "web", preflight=True)
        return self._conversation_journal.session_inputs(principal, session_id, after=after, limit=limit,
            goal_session_exists=self._session_drive.has_goal(principal, session_id))

    def session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str):
        self.authorize_entry(principal, "web", preflight=True)
        item = self._conversation_journal.session_input(principal, session_id, request_id)
        if item is None:
            raise ConversationOperationNotFound("输入不存在")
        return item

    def withdraw_session_input(self, principal: AuthenticatedPrincipal, session_id: SessionId, request_id: str):
        self.authorize_entry(principal, "web")
        receipt = self._conversation_journal.withdraw_session_input(principal, session_id, request_id)
        self._wake_session(principal, session_id)
        return receipt

    def observe_session(self, principal: AuthenticatedPrincipal, session_id: SessionId, cursor: str | None):
        self.authorize_entry(principal, "web", preflight=True)
        return self._session_observation.frame(principal, session_id, cursor)

    async def wait_session(self, principal: AuthenticatedPrincipal, session_id: SessionId):
        self.authorize_entry(principal, "web", preflight=True)
        idle = await self._session_observation.wait(principal, session_id)
        self.authorize_entry(principal, "web", preflight=True)
        return idle

    def read_task_outcome(self, task: ParentTaskBinding, *, at: str | None, after: str | None,
                          limit: int) -> TaskOutcomePage:
        self.authorize_entry(task.principal, "web", preflight=True)
        return self._task_outcomes.read(task, at=at, after=after, limit=limit)

    def subscribe_session(self, principal: AuthenticatedPrincipal, session_id: SessionId, hint):
        return self._session_observation.subscribe(principal, session_id, hint)

    @contextmanager
    def project_session(
        self, principal: AuthenticatedPrincipal, consumers: tuple[SessionConsumer, ...],
        *, selection: EventSelection = EventSelection(),
    ) -> Iterator[LifecycleReader]:
        authorize = partial(self.authorize_entry, principal, "web", preflight=True)
        authorize()
        reader = LifecycleReader(
            self._conversation_journal.observation, principal, consumers=consumers, prompts=self._prompts,
            authorize=authorize, selection=selection,
        )
        try:
            yield reader
        finally:
            reader.close()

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
        return self._session_goals is not None

    def session_goal(self, session_id: SessionId, *, principal: AuthenticatedPrincipal, command: str | None = None) -> SessionGoalView:
        self.authorize_entry(principal, "web", preflight=command is None)
        if session_id.startswith("child_") or self._session_goals is None or self._goal_host is None:
            raise ConversationOperationNotFound("会话 Goal 不可用")
        if command is None or command.strip().lower() == "/goal":
            return self._session_goals.get(principal, session_id)
        view = self._session_goals.command(principal, session_id, command)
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
            if scope.principal == principal and selection.includes(scope, event.type) and agent.visible(scope):
                self.authorize_entry(principal, "web", preflight=True)
                consume(event)

        agent = self._conversation_service.agent_events
        with (agent.observers.bind(publish, owner=consume),
              self._capability_events.observers.bind(publish, owner=consume)):
            yield

    def bind_agent_extension(self, extension: AgentExtension, *, selection: EventSelection = EventSelection()) -> AbstractContextManager[None]:
        return self._conversation_service.agent_events.bind(extension, selection=selection)

    def conversation_trace(self, turn_id: str, *, principal):
        trace = self._conversation_service.trace(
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
        return tuple(session for session in self._conversation_service.list_sessions(principal=principal)
                     if not session.session_id.startswith("child_"))

    def conversation_session_history(
        self, session_id: SessionId, *, principal: AuthenticatedPrincipal,
    ) -> tuple[ObservedTurn, ...]:
        self.authorize_entry(principal, "web", preflight=True)
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("conversation session not found")
        return self._session_observation.history(principal, session_id)

    def answer_plan_review(self, *, principal: AuthenticatedPrincipal, session_id: SessionId,
                           turn_id: TurnId, request_id: str, vote: PlanReviewVote):
        self.authorize_entry(principal, "web")
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("轮次不存在")
        scope = ExecutionScope(principal=principal, turn_id=turn_id, session_id=session_id)
        result = self._conversation_journal.resolve_plan_review(scope, request_id, vote,
            channel_available=self._conversation_service.question_channel_open(principal, "web"))
        self._wake_session(principal, session_id)
        return result

    def answer_question(self, *, principal: AuthenticatedPrincipal, session_id: SessionId,
                        turn_id: TurnId, request_id: str, answer: str):
        self.authorize_entry(principal, "web")
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("轮次不存在")
        result = self._conversation_service.answer_question(
            principal=principal, session_id=session_id, turn_id=turn_id, request_id=request_id, answer=answer,
        )
        self._wake_session(principal, session_id)
        return result

    def decide_approval(self, *, principal: AuthenticatedPrincipal, session_id: SessionId, turn_id: TurnId,
                        request_id: str, command_digest: str, decision: ApprovalDecision) -> ApprovalDecisionReceipt:
        self.authorize_entry(principal, "web")
        if session_id.startswith("child_"):
            raise ConversationOperationNotFound("轮次不存在")
        result = self._conversation_service.decide_approval(principal=principal, session_id=session_id, turn_id=turn_id,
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
