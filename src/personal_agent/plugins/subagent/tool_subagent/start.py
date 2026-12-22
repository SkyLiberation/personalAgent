"""Build the start tool from the allowed profiles and workspace grants."""

from collections.abc import Callable


from pydantic import BaseModel, ConfigDict, Field

from personal_agent.kernel.contracts.agent import SubagentProfile
from personal_agent.kernel.contracts.background import (
    ParentTaskBinding,
)
from personal_agent.kernel.contracts.tool import (
    ToolArtifact,
    ToolDefinition,
    ToolError,
)
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext
from personal_agent.plugins.subagent.subagent.contracts import (
    ChildAdmissionUnknown,
    ChildRole,
)
from personal_agent.plugins.subagent.subagent.runtime import SubagentRuntime
from personal_agent.plugins.subagent.tool_subagent.bindings import (
    accepted,
    authorized_inputs,
    deferred_tool_definition,
)


class _Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StartAgent(_Arguments):
    profile: str = Field(min_length=1, max_length=80)
    task: str = Field(min_length=1, max_length=8000)
    input_refs: tuple[str, ...] = Field(
        default=(), description="Exact file_path values of the visible artifacts the child may read."
    )


class ScopedStartAgent(StartAgent):
    output_paths: tuple[str, ...] = Field(
        description=(
            "Every workspace output file that this child is authorized to create or change. "
            "Use the exact requested names and casing. Use an empty list for a read-only child."
        )
    )


def start_child(
    args: StartAgent,
    context: ToolGatewayContext,
    *,
    parent: ParentTaskBinding,
    agents: SubagentRuntime,
    output_paths_for: Callable[[tuple[str, ...]], tuple[str, ...]],
    role: ChildRole | None = None,
) -> ToolArtifact:
    paths = args.output_paths if isinstance(args, ScopedStartAgent) else ()
    try:
        return accepted(
            agents.start(
                parent=parent,
                action_id=context.tool_call_id,
                profile=args.profile,
                task=args.task,
                input_refs=authorized_inputs(args.input_refs, context),
                output_paths=output_paths_for(paths),
                source_platform=context.source_platform or "web",
                role=role,
            )
        )
    except ChildAdmissionUnknown as error:
        raise ToolError(str(error), kind="unknown") from error


def start_definition(
    parent_for: Callable[[ToolGatewayContext], ParentTaskBinding],
    agents: SubagentRuntime,
    profiles: tuple[SubagentProfile, ...],
    output_paths_for: Callable[[tuple[str, ...]], tuple[str, ...]],
    requires_workspace_scope: bool,
) -> ToolDefinition:
    def start(args: StartAgent, context: ToolGatewayContext) -> ToolArtifact:
        return start_child(args, context, parent=parent_for(context), agents=agents, output_paths_for=output_paths_for)

    description = "Start bounded work and receive a handle immediately. Put attachment file_path values in input_refs. "
    if requires_workspace_scope:
        description += (
            "To assign file writing to a child, put every exact destination in output_paths. "
            "Paths mentioned only in the task text do not grant access. "
        )
    description += "Profiles: " + ", ".join(
        f"{profile.agent_id} ({'continuable local session' if profile.protocol == 'local' else 'single external run'}): "
        f"{profile.description}"
        for profile in profiles
    )
    return deferred_tool_definition(
        "start_agent",
        ScopedStartAgent if requires_workspace_scope else StartAgent,
        description,
        start,
        group="delegation",
        profiles=profiles,
    )
