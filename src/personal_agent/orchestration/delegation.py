"""Install team operations and bind child execution to the live parent grant."""

from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack
from dataclasses import dataclass
from functools import partial

from personal_agent.agents import AgentGateway, GPTResearcherA2AAdapter
from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation import ConversationService, LoopBudgetPolicy
from personal_agent.application.conversation.child_budget import ChildWorkBudget
from personal_agent.application.conversation.deferred_authorization import DeferredWorkAuthorization
from personal_agent.application.conversation.deferred_controls import (
    collaboration_guidance,
    deferred_control_definitions,
)
from personal_agent.application.conversation.deferred_runtime import DeferredConversation
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.team_messaging import TeamMessaging
from personal_agent.application.conversation.team_tools import TeamAccess, team_definitions
from personal_agent.application.delegation import ChildActivation, ContinuableAgents
from personal_agent.infra.storage.postgres_continuable_agent_store import PostgresContinuableAgentStore
from personal_agent.infra.storage.sqlite_conversation_journal import SqliteInteractionJournal
from personal_agent.infra.storage.sqlite_team_tasks import SqliteTeamTasks
from personal_agent.kernel.config import Settings
from personal_agent.kernel.config_models import DeferredWorkConfig
from personal_agent.kernel.contracts.agent import AgentGovernance, SubagentProfile
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.prompt_registry import PromptCatalog

from .bash_execution import InstalledBash
from .conversation_tools import PluginContribution, ToolGroup
from .deferred_tool_access import DeferredToolAccess
from .deferred_workspace import DeferredWorkspace
from .local_child_agent import LocalChildAgent

BuildChild = Callable[
    [ChildActivation, Callable[[InteractionTrace | None], None], ChildWorkBudget], AbstractContextManager[ConversationService]
]


def _local_profile(
    config: DeferredWorkConfig, prompts: PromptCatalog, local_preset: AgentPreset | None
) -> SubagentProfile | None:
    if not config.local_agents:
        return None
    local_description = (
        "Run a bounded task in a separate child session and continue it with new evidence later."
    )
    if local_preset is not None:
        local_description += " " + prompts.render(
            "conversation.deferred.preset",
            preset_id=local_preset.id,
            tools=", ".join(local_preset.tools.allow or ()) or "—",
        )
    if config.workspace_writers or config.workspace_handles:
        local_description += (
            " For file creation, assign exact output paths and direct the child to the "
            "governed workspace tools instead of shell execution. Available writer tool names: "
            + ", ".join(sorted(set(config.workspace_writers) | set(config.workspace_handles)))
            + "."
        )
    return SubagentProfile(
        agent_id="local",
        provider="conversation",
        protocol="local",
        description=local_description,
        task_types=("delegation",),
        allowed_operations=("delegate", "read"),
        max_turns=config.child_steps,
        max_runtime_seconds=config.deadline_seconds,
        governance=AgentGovernance(
            risk_level="low", side_effects=(), data_egress_class="none", trust_level="local"
        ),
    )


@dataclass(frozen=True, slots=True)
class Delegation:
    agents: ContinuableAgents | None
    local_profile: SubagentProfile | None
    contribution: PluginContribution


def delegation(
    settings: Settings,
    gateway: AgentGateway,
    artifacts: ArtifactService,
    journal: SqliteInteractionJournal,
    prompts: PromptCatalog,
    deferred: DeferredConversation,
    deferred_authorization: DeferredWorkAuthorization,
    deferred_tools: DeferredToolAccess,
    workspace_grants: DeferredWorkspace,
    loop_policy: LoopBudgetPolicy,
    build_conversation: BuildChild,
    bash: InstalledBash,
    workers: ExitStack,
) -> Delegation:
    if settings.gpt_researcher_a2a.enabled:
        gateway.register(GPTResearcherA2AAdapter(settings.gpt_researcher_a2a, artifacts))
    agents = None
    team = None
    config = settings.deferred_work
    local_profile = None
    if config.local_agents or settings.gpt_researcher_a2a.enabled:
        local_preset = config.selected_preset()
        local_profile = _local_profile(config, prompts, local_preset)
        child_store = PostgresContinuableAgentStore(settings.postgres_url)
        child_budget = ChildWorkBudget(
            deferred, journal, config, loop_policy, output_keys=workspace_grants.storage_keys
        )

        def build_child(activation, checkpoint):
            return build_conversation(activation, checkpoint, child_budget)

        local_agent = LocalChildAgent(
            journal=journal,
            workspace=workspace_grants,
            tool_access=deferred_tools,
            artifacts=artifacts,
            build_conversation=build_child,
            is_closed=child_store.is_closed,
            parent_closed=deferred_authorization.parent_closed,
        )
        agents = ContinuableAgents(
            gateway=gateway,
            store=child_store,
            local_profile=local_profile,
            local_preset=local_preset,
            run_local=local_agent.execute,
            cancel_local=local_agent.cancel,
            enqueue=journal.enqueue,
            reserve=child_budget.reserve,
            settle=child_budget.settle,
            is_parent_closed=deferred_authorization.parent_closed,
            max_workers=config.max_active_agents,
        )
        workers.callback(agents.shutdown)
    groups = []
    guides = ()
    if agents is not None and deferred_tools.team_enabled:
        team = TeamAccess(
            partial(deferred_tools.team_member, parent_for=deferred.parent_for),
            TeamMessaging(child_store, journal),
        )
        team_tasks = SqliteTeamTasks(settings.data_dir / "conversation_journal" / "team_tasks.sqlite3")
        groups.append(ToolGroup(tuple(team_definitions(team_tasks, team, prompts)),
                                child_grant=lambda _source, _name, _args: True))

    if agents is not None or bash.background is not None:

        def parent_for_tool(context):
            if not isinstance(context.origin, ModelToolOrigin):
                raise PermissionError("Deferred work requires an original Conversation action")
            return deferred.parent_for(context.execution_scope)

        profiles = gateway.profiles()
        if local_profile is not None:
            profiles = (local_profile, *profiles)
        controls = deferred_control_definitions(
            parent_for=parent_for_tool,
            known_work=journal.known_work,
            read_only_for=deferred.read_only,
            agents=agents,
            profiles=profiles,
            output_paths_for=workspace_grants.normalize_paths,
            team=team,
            requires_workspace_scope=settings.deferred_work.workspace_dir is not None,
            deadline_for=lambda parent: (
                (journal.budget_limits(parent) or deferred.limits(parent)).deadline_at
            ),
            prompts=prompts,
        )
        groups.append(ToolGroup(
            controls, inherits_read_only=True,
            child_grant=lambda _source, name, _args: deferred_tools.team_enabled and name == "send_to_agent",
        ))
        guides = (partial(collaboration_guidance, prompts=prompts),)
    return Delegation(agents, local_profile, PluginContribution(tuple(groups), action_guides=guides))


def delegation_tools(delegation: Delegation) -> PluginContribution:
    return delegation.contribution
