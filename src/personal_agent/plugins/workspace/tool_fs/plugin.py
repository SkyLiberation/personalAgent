"""Register artifact reads and workspace read, write and edit operations."""

from pydantic import BaseModel, StrictBool

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.artifact_read_tool import ArtifactReadContribution
from personal_agent.application.conversation.context_materialization import READ_FILE_CAPABILITY
from personal_agent.application.conversation.local_tools import artifact_reader
from personal_agent.application.conversation.ports import ConversationRevisionStore
from personal_agent.application.conversation.tools.workspace import WorkspaceEditPolicy, WorkspaceWritePolicy
from personal_agent.application.conversation.workspace_file_tools import WorkspaceFileContribution
from personal_agent.application.workspace.files import WORKSPACE_READ, WORKSPACE_WRITE
from personal_agent.kernel.contracts.prompt import PromptSpec
from personal_agent.orchestration.plugin_api import Plugin, PluginContribution, ToolGroup
from personal_agent.plugins.core.system_prompt.sections import PromptProvider, PromptSection

from ..file_actions import FILE_ACTIONS, READ_DESCRIPTION


READ_GUIDANCE = PromptSection(
    PromptSpec("files.read", "v1", (
        "For text files within tool_read_file's declared paths, use tool_read_file instead of "
        "cat, head, tail or sed to inspect text. Use start_line and limit for ranges."
    )),
    when=lambda ctx: "bash" in ctx.actions and bool(ctx.actions & {READ_FILE_CAPABILITY, WORKSPACE_READ}),
)

WRITE_GUIDANCE = PromptSection(
    PromptSpec("workspace.write.guidance", "v2",
               "Prefer tool_write to save a complete workspace file within its declared write permissions."),
    when=lambda ctx: WORKSPACE_WRITE in ctx.actions,
)


class FileToolsConfig(BaseModel, frozen=True, extra="forbid"):
    include_workspace: StrictBool = True


def file_tools(config: FileToolsConfig, reads: ArtifactReadContribution,
               journal: ConversationRevisionStore, artifacts: ArtifactService,
               workspace: WorkspaceFileContribution | None) -> PluginContribution:
    groups = []
    guidance = [READ_GUIDANCE]
    if config.include_workspace and workspace is not None:
        groups.append(ToolGroup(workspace.read_edit_definitions, step=workspace.handler, actions=FILE_ACTIONS,
                                child_grant=workspace.child_grant,
                                durable=WorkspaceEditPolicy(journal, workspace)))
        groups.append(ToolGroup(
            (workspace.write_definition,), step=workspace.write_handler, actions=FILE_ACTIONS,
            child_grant=workspace.child_grant, durable=WorkspaceWritePolicy(journal, workspace),
        ))
        guidance.append(WRITE_GUIDANCE)
    groups.append(ToolGroup(
        (artifact_reader(artifacts, READ_DESCRIPTION),), step=reads.read_handler, actions=FILE_ACTIONS,
        child_grant=lambda _source, _name, _args: True, result_reader=True,
    ))
    return PluginContribution(tuple(groups), prompt_providers=(PromptProvider(tuple(guidance)),))


PLUGIN = Plugin(file_tools, config=FileToolsConfig)
