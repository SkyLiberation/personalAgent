"""Composition of the Conversation behaviors that accompany tool declarations."""

from collections.abc import Callable
from typing import Protocol

from personal_agent.application.conversation.artifact_read_tool import ArtifactReadContribution
from personal_agent.application.conversation.control_tools import clarification_tool, restriction_tool
from personal_agent.application.conversation.job_result_turns import BASH_JOB_OUTPUT_HANDLER
from personal_agent.application.conversation.working_plan import working_plan_tool
from personal_agent.application.conversation.mcp_loading import MCPToolLoading
from personal_agent.application.conversation.models import InteractionTrace
from personal_agent.application.conversation.ports import ConversationRevisionStore, InteractionToolPort
from personal_agent.application.conversation.session_goal import SessionGoalService
from personal_agent.application.conversation.session_goal_tools import SESSION_GOAL_TOOLS, SessionGoalTools
from personal_agent.application.conversation.skill_tool import SkillToolContribution
from personal_agent.application.conversation.tool_step import CurrentToolCapabilities, HistoryResourceCheck, ToolStepHandler, ToolStepHandlers
from personal_agent.application.conversation.workspace_changes import WorkspaceChangeService
from personal_agent.application.delegation import ChildActivation
from personal_agent.kernel.contracts.tool import ConversationToolProfile, ToolDefinition
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.deferred_workspace import DeferredWorkspace


class ToolDefinitionLookup(Protocol):
    """Read-only access to the registered definition of one tool name."""

    def get_definition(self, name: str) -> ToolDefinition | None: ...


def bind_tool_step_handlers(
    current: CurrentToolCapabilities, validate_history: HistoryResourceCheck | None, *,
    tools: InteractionToolPort, journal: ConversationRevisionStore, prompts: PromptCatalog,
    skill: SkillToolContribution | None, workspace: WorkspaceChangeService | None, profile: ConversationToolProfile,
    session_goals: SessionGoalService | None = None,
) -> ToolStepHandlers:
    artifact_reads = ArtifactReadContribution(tools, journal, validate_history=validate_history, prompts=prompts)
    mcp = MCPToolLoading(prompts)
    handlers = [artifact_reads.handler, BASH_JOB_OUTPUT_HANDLER, mcp.handler(current)]
    guides = []
    if skill is not None:
        handlers.append(skill.handler)
        guides.append(skill.guidance)
    local_capabilities = []
    if session_goals is not None:
        goals = SessionGoalTools(session_goals, journal, prompts)
        handlers.append(goals.handler)
        local_capabilities.extend(goals.capabilities)
    if workspace is not None and profile.enables("workspace_changes"):
        handlers.append(workspace.tool_handler(prompts))
        local_capabilities.append(workspace.tool_capability)
    guides.append(mcp.guidance)
    controls = (
        working_plan_tool(prompts, lambda trace: journal.session_runs(principal=trace.principal, session_id=trace.session_id)),
        clarification_tool(prompts),
        restriction_tool(prompts),
    )
    handlers.extend(ToolStepHandler(control.key, control=control) for control in controls)
    return ToolStepHandlers(tuple(handlers), guides=tuple(guides), project_loaders=mcp.project,
                            local_capabilities=tuple(local_capabilities))


def bind_parent_tool_access(
    *, tools: ToolDefinitionLookup, workspace: DeferredWorkspace, session_goals: SessionGoalService | None,
) -> Callable[[InteractionTrace, str, dict | None], bool]:
    """A shared workspace limits the parent turn to granted tools and web session-goal tools."""

    def parent_tool_access(trace: InteractionTrace, name: str, _arguments: dict | None) -> bool:
        if name in SESSION_GOAL_TOOLS:
            return session_goals is not None and trace.source_platform == "web"
        definition = tools.get_definition(name)
        return definition is not None and workspace.allows_parent(definition)

    return parent_tool_access


def bind_child_tool_access(
    activation: ChildActivation, checkpoint: Callable[[InteractionTrace | None], None], *,
    tools: ToolDefinitionLookup, workspace: DeferredWorkspace,
) -> Callable[[InteractionTrace, str, dict | None], bool]:
    """A child activation reaches only tools its workspace grants, after its lease checkpoint."""

    def child_tool_access(trace: InteractionTrace, name: str, arguments: dict | None) -> bool:
        checkpoint(trace)
        definition = tools.get_definition(name)
        return workspace.allows_child(activation, definition, arguments) if definition else False

    return child_tool_access
