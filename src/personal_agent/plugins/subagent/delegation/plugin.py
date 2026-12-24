"""Bind child execution to the live parent grant."""

from functools import partial

from personal_agent.application.conversation.contributions import ParentServices
from personal_agent.application.conversation.deferred_runtime import (
    DeferredConversation,
)
from personal_agent.application.conversation.tools.collaboration import (
    CollaborationPolicy,
)
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.deferred_workspace import DeferredWorkspace
from personal_agent.orchestration.plugin_api import (
    Plugin,
    PluginContribution,
    ToolGroup,
)
from personal_agent.plugins.execution.bash import InstalledBash
from personal_agent.plugins.subagent.agent_communication.channel import PeerChannel
from personal_agent.plugins.subagent.subagent.runtime import SubagentRuntime

from .controls import (
    control_definitions,
    wait_definition,
)
from .guidance import collaboration_guidance, deferred_batch_rejections
from .start import start_definition


def delegation_tools(
    agents: SubagentRuntime,
    binding: AgentPreset,
    settings: Settings,
    deferred: DeferredConversation,
    workspace_grants: DeferredWorkspace,
    prompts: PromptCatalog,
    bash: InstalledBash,
    channels: list[PeerChannel],
    policies: list[CollaborationPolicy],
) -> PluginContribution:
    profiles = agents.profiles.get(binding.id, ())
    (channel,) = channels or (None,)
    jobs = bash.submission(binding)
    enabled = any(agents.profiles.values())
    if not enabled and jobs is None:
        return PluginContribution()

    def parent_for_tool(context):
        if not isinstance(context.origin, ModelToolOrigin):
            raise PermissionError("Deferred work requires an original Conversation action")
        return deferred.parent_for(context.execution_scope)

    controls = [wait_definition(parent_for_tool, deferred, prompts)]
    if profiles:
        controls.append(
            start_definition(
                parent_for_tool,
                agents,
                profiles,
                workspace_grants.normalize_paths,
                settings.deferred_work.workspace_dir is not None,
            )
        )
    controls.extend(
        control_definitions(
            parent_for_tool,
            agents,
            channel.messaging if channel else None,
            prompts,
            can_start=bool(profiles),
        )
    )
    actions = ToolGroup(
        tuple(controls),
        inherits_read_only=True,
        check_batch=partial(deferred_batch_rejections, prompts=prompts),
        child_grant=lambda scope, name, _args: (
            name == "send_to_agent" and channel is not None and channel.allows_child(scope)
        ),
    )
    guidance = collaboration_guidance(prompts, tuple(policies), jobs=jobs is not None)
    return PluginContribution(
        tools=(actions,),
        prompt_providers=(guidance,),
        parent=ParentServices(deferred=deferred if enabled else None),
    )


PLUGIN = Plugin(delegation_tools, collects=(PeerChannel, CollaborationPolicy))
