"""Expose the shared task board to the selected conversation preset."""

from functools import partial

from personal_agent.application.agent_team import AgentTeam
from personal_agent.application.team_board import CreateTask, GetTask, UpdateTask
from personal_agent.application.team_members import BoardRecord
from personal_agent.kernel.contracts.tool import ToolDefinition
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.plugins.subagent.tool_subagent_control.members import (
    member_definition,
)


def team_definitions(team: AgentTeam, prompts: PromptCatalog) -> tuple[ToolDefinition, ...]:
    definition = partial(member_definition, prompts, team.member_for)

    def mutate(args, member, context):
        return team.commit(args, member, context).model_dump(mode="json")

    def get(args, member, _context):
        return team.get(member, args.task_id).model_dump(mode="json")

    def list_tasks(_args, member, _context):
        return {"self": member.session_id, "tasks": [task.model_dump(mode="json") for task in team.tasks(member)]}

    return (
        definition("team_task_create", CreateTask, mutate, write=True),
        definition("team_task_list", BoardRecord, list_tasks),
        definition("team_task_get", GetTask, get),
        definition("team_task_update", UpdateTask, mutate, write=True),
    )
