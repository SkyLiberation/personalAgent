"""Translate between model arguments and the authorized task service."""

from pydantic import JsonValue

from personal_agent.application.conversation.tools.collaboration import (
    MemberQuery,
    collaboration_tool,
)
from personal_agent.kernel.contracts.tool import ToolDefinition
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext
from personal_agent.plugins.team.agent_team.contracts import (
    CreateTask,
    GetTask,
    UpdateTask,
)
from personal_agent.plugins.team.agent_team.service import TeamService


def team_definitions(team: TeamService) -> tuple[ToolDefinition, ...]:
    def mutate(args: CreateTask | UpdateTask, context: ToolGatewayContext) -> JsonValue:
        return team.commit_task(args, context).model_dump(mode="json")

    def get(args: GetTask, context: ToolGatewayContext) -> JsonValue:
        return team.get_task(args, context).model_dump(mode="json")

    def list_tasks(_args: MemberQuery, context: ToolGatewayContext) -> JsonValue:
        return team.list_tasks(context).model_dump(mode="json", by_alias=True)

    return (
        collaboration_tool(
            "team_task_create", CreateTask, mutate, write=True,
            description=(
                'Create a pending task on the shared board of this root session and its local members. '
                'Set blocked_by to prerequisite task IDs. write_scopes report overlapping relative paths. '
                'Creating a task does not start a member.'
            ),
        ),
        collaboration_tool(
            "team_task_list", MemberQuery, list_tasks,
            description=(
                'View your member ID, shared tasks, owners, dependencies and readiness.'
            ),
        ),
        collaboration_tool(
            "team_task_get", GetTask, get,
            description=(
                "Read a shared task's latest revision, status and handoff notes."
            ),
        ),
        collaboration_tool(
            "team_task_update", UpdateTask, mutate, write=True,
            description=(
                'Update a task using its latest revision. Claim a ready item, edit handoff notes and '
                'complete finished work. The lead may reassign. Release returns work to the board and '
                'reopen reactivates completed tasks. Send a message to wake the next member.'
            ),
        ),
    )
