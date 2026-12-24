"""Specialize an authorized local child without changing the deployed preset."""

from collections.abc import Iterator

from personal_agent.application.conversation.deferred_results import parent_task
from personal_agent.application.conversation.deferred_runtime import (
    DeferredConversation,
)
from personal_agent.application.conversation.file_tools import role_file_tools
from personal_agent.application.conversation.models import (
    EffectiveToolCapability,
    InteractionTrace,
)
from personal_agent.governance.tool_registry import ToolRegistry
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.tool import (
    AgentPreset,
    ToolArtifact,
)
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.agent_roles import AgentRoles
from personal_agent.orchestration.deferred_tool_access import DeferredToolAccess
from personal_agent.orchestration.deferred_workspace import DeferredWorkspace
from personal_agent.orchestration.plugin_api import (
    Plugin,
    PluginContribution,
    ToolGroup,
)
from personal_agent.plugins.core.system_prompt.sections import PromptProvider, PromptSection, PromptVariable
from personal_agent.plugins.core.tools.step import ToolStepHandler
from personal_agent.plugins.subagent.subagent.contracts import ChildRole
from personal_agent.plugins.subagent.subagent.runtime import SubagentRuntime

from ..delegation.bindings import deferred_tool_definition
from ..delegation.start import start_child
from .declaration import ScopedStartRoleAgent, StartRoleAgent, project_assignment


def dynamic_role(
    binding: AgentPreset,
    roles: AgentRoles,
    agents: SubagentRuntime,
    settings: Settings,
    deferred: DeferredConversation,
    access: DeferredToolAccess,
    workspace: DeferredWorkspace,
    prompts: PromptCatalog,
    registry: ToolRegistry,
) -> Iterator[PluginContribution]:
    profiles = tuple(p for p in agents.profiles.get(binding.id, ()) if p.protocol == "local")
    presets = {p.agent_id: roles.child(binding, p.agent_id) for p in profiles}

    def project(tool: EffectiveToolCapability, trace: InteractionTrace, platform: str) -> EffectiveToolCapability:
        parent = parent_task(trace)
        candidates = {name: tuple(sorted(role_file_tools(access.role_tools(parent, preset, platform))))
                      for name, preset in presets.items()}
        return project_assignment(tool, candidates, prompts)

    def start(args: StartRoleAgent, context: ToolGatewayContext) -> ToolArtifact:
        if not isinstance(context.origin, ModelToolOrigin) or args.profile not in presets:
            raise PermissionError(prompts.render("conversation.role.invalid"))
        parent = deferred.parent_for(context.execution_scope)
        paths = args.output_paths if isinstance(args, ScopedStartRoleAgent) else ()
        allowed = role_file_tools(access.role_tools(parent, presets[args.profile], context.source_platform or "web", paths))
        if not set(args.tools).issubset(allowed):
            raise PermissionError(prompts.render("conversation.role.invalid"))
        role = ChildRole(persona=args.persona, tools=tuple(tool for name in args.tools for tool in allowed[name]))
        return start_child(
            args, context, parent=parent, agents=agents, output_paths_for=workspace.normalize_paths, role=role
        )

    # The preset owns this restriction even when it has no eligible local members.
    restore = registry.restrict(deny=frozenset({"start_agent"}))
    try:
        if not profiles:
            yield PluginContribution()
            return
        arguments = ScopedStartRoleAgent if settings.deferred_work.workspace_dir is not None else StartRoleAgent
        tool = deferred_tool_definition(
            "start_role_agent",
            arguments,
            prompts.render("conversation.role.start"),
            start,
            group="delegation",
            profiles=profiles,
        )
        handler = ToolStepHandler("dynamic_role.v1", tool_names=frozenset({tool.name}), project=project)
        guidance = PromptSection(
            prompts.get("conversation.role.guidance"),
            variables=(PromptVariable("max_active_agents", str(settings.deferred_work.max_active_agents)),),
            when=lambda context: tool.name in context.actions,
        )
        yield PluginContribution(
            tools=(ToolGroup((tool,), step=handler, inherits_read_only=True),),
            prompt_providers=(PromptProvider((guidance,)),),
        )
    finally:
        restore()


PLUGIN = Plugin(dynamic_role, requires=("delegation",))
