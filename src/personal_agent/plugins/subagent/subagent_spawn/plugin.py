"""Independent local sessions are created through the shared Agent factory."""

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.deferred_authorization import (
    DeferredWorkAuthorization,
)
from personal_agent.kernel.config import Settings
from personal_agent.kernel.config_models import DeferredWorkConfig
from personal_agent.kernel.contracts.agent import AgentGovernance, SubagentProfile
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.orchestration.agent_roles import AgentRoles
from personal_agent.orchestration.deferred_tool_access import DeferredToolAccess
from personal_agent.orchestration.deferred_workspace import DeferredWorkspace
from personal_agent.orchestration.plugin_api import Plugin
from personal_agent.plugins.core.agent.plugin import Agents
from personal_agent.plugins.core.session_data.journal import SessionData
from personal_agent.plugins.core.session_store.store import SessionStore
from personal_agent.plugins.subagent.subagent.contracts import (
    ActivationResult,
    ActivationStore,
    unstarted_result,
)
from personal_agent.plugins.subagent.subagent.provider import (
    Attempt,
    Capabilities,
    SubagentProvider,
)

from .host import LocalChildAgent

DEFERRED_PRESET_TEXT = (
    'Local children use the fixed preset {preset_id}. Their tool allow-list is {tools}. Specify '
    'the work you need the child to perform in its task.'
)


def _local_profile(
    config: DeferredWorkConfig, local_preset: AgentPreset | None
) -> SubagentProfile:
    local_description = "Run a bounded task in a separate child session and continue it with new evidence later."
    if local_preset is not None:
        local_description += " " + DEFERRED_PRESET_TEXT.format(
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
        max_runtime_seconds=config.deadline_seconds,
        governance=AgentGovernance(risk_level="low", side_effects=(), data_egress_class="none", trust_level="local"),
    )


def spawn_provider(
    settings: Settings,
    roles: AgentRoles,
    sessions: SessionStore,
    journal: SessionData,
    workspace: DeferredWorkspace,
    access: DeferredToolAccess,
    artifacts: ArtifactService,
    drivers: Agents,
    store: ActivationStore,
    authorization: DeferredWorkAuthorization,
) -> SubagentProvider:
    config = settings.deferred_work
    children = {
        name: _local_profile(config, roles.children.get(name))
        for name in roles.local_profiles
        if config.local_agents
    }
    offers = {
        root.id: tuple(children[name] for name in roles.members(root))
        for root in roles.roots.values()
        if config.local_agents and "delegation" in root.plugins
    }
    local = LocalChildAgent(
        sessions=sessions,
        journal=journal,
        workspace=workspace,
        tool_access=access,
        artifacts=artifacts,
        agents=drivers,
        stopping=store.stopping,
        authorized_parent=authorization.authorized_parent,
    )

    def advance(attempt: Attempt) -> ActivationResult | None:
        activation = attempt.lease.activation
        if not (attempt.closed or attempt.expired):
            return local.execute(activation, attempt.renew)
        if attempt.lease.version == 1:
            return unstarted_result(closed=attempt.closed)
        return local.cancel(activation, "cancelled" if attempt.closed else "timed_out")

    return SubagentProvider("spawn", Capabilities(continuable=True, output_paths=True, roles=True), offers, advance)


PLUGIN = Plugin(host_services=(spawn_provider,))
