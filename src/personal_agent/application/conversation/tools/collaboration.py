"""Tool metadata and policy selection shared by collaboration plugins."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from pydantic import BaseModel, ConfigDict, JsonValue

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


# Both operations have the same published, parameterless JSON schema.
class MemberQuery(BaseModel):
    model_config = ConfigDict(title="BoardRecord", extra="forbid", frozen=True)


@dataclass(frozen=True, slots=True)
class CollaborationPolicy:
    required: frozenset[str]
    prompt: str


Args = TypeVar("Args", bound=BaseModel)


def collaboration_tool(
    prompts: PromptCatalog,
    name: str,
    args_type: type[Args],
    run: Callable[[Args, ToolGatewayContext], JsonValue],
    *,
    write: bool = False,
    waiting: bool = False,
) -> ToolDefinition:
    description = prompts.render(f"conversation.team.{name}")
    schema = args_type.model_json_schema()

    def invoke(args: Args, context: ToolGatewayContext) -> ToolArtifact:
        try:
            result = run(args, context)
        except ValueError as error:
            raise ToolError(str(error), kind="invalid_param") from error
        except PermissionError as error:
            raise ToolError(str(error), kind="permission") from error
        return ToolArtifact(ok=True, data=result)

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
