"""Bind child execution to the live parent grant."""

from collections.abc import Mapping
from contextlib import ExitStack
from dataclasses import dataclass
from functools import partial
from types import MappingProxyType

from personal_agent.application.conversation.agent_events import PromptExtension
from personal_agent.agents import AgentGateway
from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.deferred_results import DeferredUsage
from personal_agent.application.conversation.deferred_authorization import DeferredWorkAuthorization
from personal_agent.application.conversation.deferred_controls import (
    MemberPolicy,
    collaboration_guidance,
    deferred_batch_rejections,
    deferred_control_definitions,
)
from personal_agent.application.conversation.deferred_runtime import DeferredConversation
from personal_agent.application.conversation.contributions import ParentServices
from personal_agent.application.delegation import ChildActivation, ContinuableAgents, LocalAgentResult
from personal_agent.infra.storage.postgres_continuable_agent_store import PostgresContinuableAgentStore
from personal_agent.infra.storage.sqlite_conversation_journal import SqliteInteractionJournal
from personal_agent.kernel.config import Settings
from personal_agent.kernel.config_models import DeferredWorkConfig
from personal_agent.kernel.contracts.agent import AgentGovernance, SubagentProfile
from personal_agent.kernel.contracts.background import ParentTaskBinding
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.prompt_registry import PromptCatalog

from .agent_communication import PeerChannel
from .agent_plugin import Agents
from .agent_roles import AgentRoles
from .bash_execution import InstalledBash
from .conversation_tools import PluginContribution, ToolGroup
from .deferred_tool_access import DeferredToolAccess
from .deferred_workspace import DeferredWorkspace
from .local_child_agent import LocalChildAgent


def _local_profile(
    config: DeferredWorkConfig, prompts: PromptCatalog, local_preset: AgentPreset | None
) -> SubagentProfile:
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
        agent_id=local_preset.id if local_preset else "local",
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
    profiles: Mapping[str, tuple[SubagentProfile, ...]]


def _member_profiles(
    roles: AgentRoles, config: DeferredWorkConfig, gateway: AgentGateway, prompts: PromptCatalog,
) -> Mapping[str, tuple[SubagentProfile, ...]]:
    """Compile the same ordered selection for model declarations, admission and recovery."""
    local = {
        name: _local_profile(config, prompts, roles.children.get(name))
        for name in roles.local_profiles if config.local_agents
    }
    if local.keys() & set(gateway.agent_ids):
        raise ValueError("本地成员预设与外部 Agent 名称冲突")
    external = {profile.agent_id: profile for profile in gateway.profiles()}
    selected = {}
    for root in roles.roots.values():
        if "delegation" not in root.plugins:
            continue
        names = roles.members(root) if config.local_agents else ()
        remote = root.external_agents if root.external_agents is not None else tuple(external)
        if unavailable := set(remote).difference(external):
            raise ValueError(f"预设 {root.id} 指定了未启用的外部成员 {sorted(unavailable)}")
        selected[root.id] = (*(local[name] for name in names), *(external[name] for name in remote))
    return MappingProxyType(selected)


def child_sessions(settings: Settings) -> PostgresContinuableAgentStore:
    return PostgresContinuableAgentStore(settings.postgres_url)


def delegation(
    child_store: PostgresContinuableAgentStore,
    settings: Settings,
    roles: AgentRoles,
    gateway: AgentGateway,
    artifacts: ArtifactService,
    journal: SqliteInteractionJournal,
    prompts: PromptCatalog,
    deferred: DeferredConversation,
    deferred_authorization: DeferredWorkAuthorization,
    deferred_tools: DeferredToolAccess,
    workspace_grants: DeferredWorkspace,
    drivers: Agents,
    workers: ExitStack,
) -> Delegation:
    agents = None
    config = settings.deferred_work
    profiles = _member_profiles(roles, config, gateway, prompts)

    def resolve(parent: ParentTaskBinding, name: str) -> tuple[SubagentProfile, AgentPreset | None]:
        binding = deferred.parent_trace(parent).agent_binding
        if roles.roots.get(binding.id) != binding:
            raise PermissionError("父会话的委派配置已变化")
        for profile in profiles.get(binding.id, ()):
            if profile.agent_id == name:
                return profile, roles.child(binding, name) if profile.protocol == "local" else None
        raise PermissionError("成员预设不可用")

    if config.local_agents or gateway.profiles() or (settings.postgres_url and child_store.has_pending_work()):
        def reserve(activation: ChildActivation) -> None:
            if not deferred.reserve(activation.parent, activation.activation_ref, child_ref=activation.child_ref,
                                    output_paths=workspace_grants.storage_keys(activation.output_paths)):
                raise PermissionError("任务的共享额度或写入授权不足。")

        def settle(activation: ChildActivation, result: LocalAgentResult) -> None:
            actual = (DeferredUsage(tokens=result.tokens, steps=result.steps)
                      if activation.session.protocol == "local" else None)
            deferred.settle_child(activation.parent, activation.activation_ref, actual)

        local_agent = LocalChildAgent(
            journal=journal,
            workspace=workspace_grants,
            tool_access=deferred_tools,
            artifacts=artifacts,
            agents=drivers,
            is_closed=child_store.is_closed,
            authorized_parent=deferred_authorization.authorized_parent,
        )
        agents = ContinuableAgents(
            gateway=gateway,
            store=child_store,
            resolve_member=resolve,
            run_local=local_agent.execute,
            cancel_local=local_agent.cancel,
            enqueue=journal.enqueue,
            reserve=reserve,
            settle=settle,
            is_parent_closed=deferred_authorization.parent_closed,
            max_workers=config.max_active_agents,
        )
        workers.callback(agents.shutdown)
    return Delegation(agents, profiles)


def delegation_tools(
    delegation: Delegation,
    binding: AgentPreset,
    settings: Settings,
    deferred: DeferredConversation,
    workspace_grants: DeferredWorkspace,
    journal: SqliteInteractionJournal,
    prompts: PromptCatalog,
    bash: InstalledBash,
    channels: list[PeerChannel],
    policies: list[MemberPolicy],
) -> PluginContribution:
    agents = delegation.agents
    (channel,) = channels or (None,)
    jobs = bash.submission(binding)
    if agents is None and jobs is None:
        return PluginContribution()

    def parent_for_tool(context):
        if not isinstance(context.origin, ModelToolOrigin):
            raise PermissionError("Deferred work requires an original Conversation action")
        return deferred.parent_for(context.execution_scope)

    controls = deferred_control_definitions(
        parent_for=parent_for_tool,
        known_work=journal.known_work,
        read_only_for=deferred.read_only,
        agents=agents,
        profiles=delegation.profiles.get(binding.id, ()),
        output_paths_for=workspace_grants.normalize_paths,
        team=channel.access if channel else None,
        requires_workspace_scope=settings.deferred_work.workspace_dir is not None,
        deadline_for=deferred.deadline_for,
        prompts=prompts,
    )
    actions = ToolGroup(
        controls, inherits_read_only=True, check_batch=partial(deferred_batch_rejections, prompts=prompts),
        child_grant=lambda scope, name, _args: (
            name == "send_to_agent" and channel is not None and channel.allows_child(scope)
        ),
    )
    guidance = partial(collaboration_guidance, prompts=prompts, policies=tuple(policies), jobs=jobs is not None)
    return PluginContribution(
        tools=(actions,),
        hooks=(PromptExtension(guidance),),
        parent=ParentServices(deferred=deferred if agents is not None else None),
    )
