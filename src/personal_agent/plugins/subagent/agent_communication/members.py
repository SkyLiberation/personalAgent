"""Expose member discovery and bounded waiting for step input."""

from functools import partial
from time import perf_counter

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from personal_agent.application.conversation.tools.collaboration import (
    MemberQuery,
    collaboration_tool,
)
from personal_agent.kernel.contracts.tool import ToolDefinition
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext
from personal_agent.kernel.prompt_registry import PromptCatalog

from .channel import MemberMessaging


class WaitAgent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    timeout_ms: int = Field(default=30_000, ge=10_000, le=3_600_000)


def member_definitions(messaging: MemberMessaging, prompts: PromptCatalog) -> tuple[ToolDefinition, ...]:
    directory = messaging.directory
    definition = partial(collaboration_tool, prompts)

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
        definition("list_agents", MemberQuery, list_agents),
        definition("wait_agent", WaitAgent, wait_agent, waiting=True),
    )
