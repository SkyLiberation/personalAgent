"""Composition of the Conversation behaviors that accompany tool declarations."""

from personal_agent.application.conversation.artifact_read_tool import ArtifactReadContribution
from personal_agent.application.conversation.control_tools import clarification_tool, restriction_tool
from personal_agent.application.conversation.working_plan import working_plan_tool
from personal_agent.application.conversation.mcp_loading import MCPToolLoading
from personal_agent.application.conversation.ports import ConversationRevisionStore, InteractionToolPort
from personal_agent.application.conversation.session_goal import SessionGoalService
from personal_agent.application.conversation.session_goal_tools import SessionGoalTools
from personal_agent.application.conversation.skill_tool import SkillToolContribution
from personal_agent.application.conversation.tool_step import CurrentToolCapabilities, HistoryResourceCheck, ToolStepHandler, ToolStepHandlers
from personal_agent.application.conversation.workspace_changes import WorkspaceChangeService
from personal_agent.kernel.contracts.tool import ConversationToolProfile
from personal_agent.kernel.prompt_registry import PromptCatalog


def bind_tool_step_handlers(
    current: CurrentToolCapabilities, validate_history: HistoryResourceCheck | None, *,
    tools: InteractionToolPort, journal: ConversationRevisionStore, prompts: PromptCatalog,
    skill: SkillToolContribution | None, workspace: WorkspaceChangeService | None, profile: ConversationToolProfile,
    session_goals: SessionGoalService | None = None,
) -> ToolStepHandlers:
    artifact_reads = ArtifactReadContribution(tools, journal, validate_history=validate_history, prompts=prompts)
    mcp = MCPToolLoading(prompts)
    handlers = [artifact_reads.handler, mcp.handler(current)]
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
