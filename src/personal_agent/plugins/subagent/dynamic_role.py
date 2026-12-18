"""Specialize an authorized local child without changing the deployed preset."""

import json
from copy import deepcopy

from personal_agent.application.conversation.deferred_controls import (
    ScopedStartAgent,
    StartAgent,
    deferred_tool_definition,
    start_child,
)
from personal_agent.application.conversation.deferred_results import parent_task
from personal_agent.application.conversation.deferred_runtime import (
    DeferredConversation,
)
from personal_agent.application.conversation.models import (
    EffectiveToolCapability,
    InteractionTrace,
)
from personal_agent.application.delegation import ChildRole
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
    PluginContribution,
    ToolGroup,
)
from personal_agent.plugins.core.tools.step import ToolStepHandler

from .delegation import Delegation


class StartRoleAgent(StartAgent, ChildRole):
    pass


class ScopedStartRoleAgent(ScopedStartAgent, StartRoleAgent):
    pass


def dynamic_role(
    binding: AgentPreset, roles: AgentRoles, delegation: Delegation, settings: Settings,
    deferred: DeferredConversation, access: DeferredToolAccess, workspace: DeferredWorkspace,
    prompts: PromptCatalog,
) -> PluginContribution:
    profiles = tuple(p for p in delegation.profiles.get(binding.id, ()) if p.protocol == "local")
    agents = delegation.agents
    if agents is None or not profiles:
        return PluginContribution()
    presets = {p.agent_id: roles.child(binding, p.agent_id) for p in profiles}

    def project(tool: EffectiveToolCapability, trace: InteractionTrace, platform: str) -> EffectiveToolCapability:
        parent = parent_task(trace)
        choices = {name: access.role_tools(parent, preset, platform) for name, preset in presets.items()}
        names = sorted({name for group in choices.values() for name in group})
        schema = deepcopy(tool.input_schema)
        selection = schema["properties"]["tools"]
        selection["uniqueItems"] = True
        if names:
            selection["items"]["enum"] = names
        else:
            selection["maxItems"] = 0
        description = prompts.render("conversation.role.choices", choices=json.dumps(choices, ensure_ascii=False))
        return tool.model_copy(update={"input_schema": schema, "description": tool.description + " " + description})

    def start(args: StartRoleAgent, context: ToolGatewayContext) -> ToolArtifact:
        if not isinstance(context.origin, ModelToolOrigin) or args.profile not in presets:
            raise PermissionError(prompts.render("conversation.role.invalid"))
        parent = deferred.parent_for(context.execution_scope)
        paths = args.output_paths if isinstance(args, ScopedStartRoleAgent) else ()
        allowed = access.role_tools(parent, presets[args.profile], context.source_platform or "web", paths)
        if not set(args.tools).issubset(allowed):
            raise PermissionError(prompts.render("conversation.role.invalid"))
        role = ChildRole(persona=args.persona, tools=args.tools)
        return start_child(args, context, parent=parent, agents=agents, profiles=profiles,
                           read_only_for=deferred.read_only, deadline_for=deferred.deadline_for,
                           output_paths_for=workspace.normalize_paths, role=role)

    arguments = ScopedStartRoleAgent if settings.deferred_work.workspace_dir is not None else StartRoleAgent
    tool = deferred_tool_definition("start_role_agent", arguments, prompts.render("conversation.role.start"),
                                    start, group="delegation", profiles=profiles)
    handler = ToolStepHandler("dynamic_role.v1", tool_names=frozenset({tool.name}), project=project)
    return PluginContribution(tools=(ToolGroup((tool,), step=handler, inherits_read_only=True),))
