"""Member-bound tool contract, discovery and message waiting."""

from collections.abc import Callable
from functools import partial
from time import perf_counter
from typing import TypeVar

from pydantic import BaseModel, Field, JsonValue

from personal_agent.application.team_members import BoardRecord, TeamMember
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.tool import (
    ToolArtifact,
    ToolBindingIdentity,
    ToolDefinition,
    ToolError,
    ToolGovernance,
)
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.plugins.subagent.subagent.messaging import TeamAccess

Args = TypeVar("Args", bound=BaseModel)


class WaitAgent(BoardRecord):
    timeout_ms: int = Field(default=30_000, ge=10_000, le=3_600_000)


def member_definition(
    prompts: PromptCatalog,
    member_for: Callable[[ToolGatewayContext], TeamMember],
    name: str,
    args_type: type[Args],
    run: Callable[[Args, TeamMember, ToolGatewayContext], JsonValue],
    *,
    write: bool = False,
    waiting: bool = False,
) -> ToolDefinition:
    description = prompts.render(f"conversation.team.{name}")
    schema = args_type.model_json_schema()

    def invoke(args, context):
        try:
            data = run(args, member_for(context), context)
        except ValueError as error:
            raise ToolError(str(error), kind="invalid_param") from error
        except PermissionError as error:
            raise ToolError(str(error), kind="permission") from error
        return ToolArtifact(ok=True, data=data)

    return ToolDefinition(
        name=name,
        description=description,
        input_schema=schema,
        binding=ToolBindingIdentity(
            operation_id=name, branch_id="conversation", definition_digest=canonical_digest((name, schema, description))
        ),
        governance=ToolGovernance(
            business_effect="write" if write else "read",
            retry_safe=True,
            concurrency="exclusive" if write or waiting else "parallel",
            timeout_seconds=None if waiting else 30.0,
            permission_scope="conversation:team_tasks",
            side_effects=("write_local",) if write else ("read_local",),
        ),
        validate_arguments=args_type.model_validate,
        execute=invoke,
        group="agent_teams",
        conversation_only=True,
        strict=False,
    )


def member_definitions(access: TeamAccess, prompts: PromptCatalog) -> tuple[ToolDefinition, ...]:
    member_for, messaging = access.member_for, access.messaging
    definition = partial(member_definition, prompts, member_for)

    def list_agents(_args, member, _context):
        return {"self": member.session_id, "lead": member.root.session_id, "members": messaging.members(member)}

    def wait_agent(args: WaitAgent, member: TeamMember, context: ToolGatewayContext):
        deadline = perf_counter() + args.timeout_ms / 1000
        if context.deadline is not None:
            deadline = min(deadline, context.deadline)
        received = messaging.wait(context.execution_scope, deadline, lambda: member_for(context) == member)
        return {"timed_out": not received}

    return (
        definition("list_agents", BoardRecord, list_agents),
        definition("wait_agent", WaitAgent, wait_agent, waiting=True),
    )
