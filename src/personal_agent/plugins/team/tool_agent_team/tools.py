"""Translate between model arguments and the authorized task service."""

from functools import partial

from pydantic import JsonValue

from personal_agent.application.conversation.tools.collaboration import (
    MemberQuery,
    collaboration_tool,
)
from personal_agent.kernel.contracts.tool import ToolDefinition
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.plugins.team.agent_team.contracts import (
    CreateTask,
    GetTask,
    UpdateTask,
)
from personal_agent.plugins.team.agent_team.service import TeamService


def team_definitions(team: TeamService, prompts: PromptCatalog) -> tuple[ToolDefinition, ...]:
    definition = partial(collaboration_tool, prompts)

    def mutate(args: CreateTask | UpdateTask, context: ToolGatewayContext) -> JsonValue:
        return team.commit_task(args, context).model_dump(mode="json")

    def get(args: GetTask, context: ToolGatewayContext) -> JsonValue:
        return team.get_task(args, context).model_dump(mode="json")

    def list_tasks(_args: MemberQuery, context: ToolGatewayContext) -> JsonValue:
        return team.list_tasks(context).model_dump(mode="json", by_alias=True)

    return (
        definition("team_task_create", CreateTask, mutate, write=True),
        definition("team_task_list", MemberQuery, list_tasks),
        definition("team_task_get", GetTask, get),
        definition("team_task_update", UpdateTask, mutate, write=True),
    )
