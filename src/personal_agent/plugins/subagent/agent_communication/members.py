"""Expose member discovery and bounded waiting for step input."""

from time import perf_counter

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from personal_agent.application.conversation.tools.collaboration import (
    MemberQuery,
    collaboration_tool,
)
from personal_agent.kernel.contracts.tool import ToolDefinition
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext

from .channel import MemberMessaging


class WaitAgent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    timeout_ms: int = Field(default=30_000, ge=10_000, le=3_600_000)


def member_definitions(messaging: MemberMessaging) -> tuple[ToolDefinition, ...]:
    directory = messaging.directory

    def list_agents(_args: MemberQuery, context: ToolGatewayContext) -> JsonValue:
        member = directory.resolve(context)
        return {"self": member.session_id, "lead": member.root.session_id, "members": directory.visible_ids(member)}

    def wait_agent(args: WaitAgent, context: ToolGatewayContext) -> JsonValue:
        member = directory.resolve(context)
        deadline = perf_counter() + args.timeout_ms / 1000
        if context.deadline is not None:
            deadline = min(deadline, context.deadline)
        received = messaging.wait(context.execution_scope, deadline, lambda: directory.resolve(context) == member)
        return {"timed_out": not received}

    return (
        collaboration_tool(
            "list_agents", MemberQuery, list_agents,
            description=(
                'List your ID, the lead and reachable local members of this task. Copy the exact '
                'recipient ID into child_ref.'
            ),
        ),
        collaboration_tool(
            "wait_agent", WaitAgent, wait_agent, waiting=True,
            description=(
                'Wait for team messages, completion notifications or user steering in this turn. Defaults '
                'to 30 seconds. Return immediately if input is pending. When timed_out is false the input '
                'is delivered at the next model step.'
            ),
        ),
    )
