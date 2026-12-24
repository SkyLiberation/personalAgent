"""Mount content operations in stable model order and bind file sources."""

from pydantic import BaseModel, StrictBool

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.artifact_read_tool import (
    ArtifactReadContribution,
)
from personal_agent.application.conversation.file_search import TextMatcher
from personal_agent.application.conversation.file_tools import FILE_ACTIONS
from personal_agent.application.conversation.local_tools import artifact_reader
from personal_agent.application.conversation.ports import ConversationRevisionStore
from personal_agent.application.conversation.tools.artifacts import ArtifactWritePolicy
from personal_agent.application.conversation.tools.workspace import WorkspaceEditPolicy, WorkspaceWritePolicy
from personal_agent.application.conversation.workspace_file_tools import (
    WorkspaceFileContribution,
)
from personal_agent.application.workspace.files import WORKSPACE_WRITE
from personal_agent.kernel.config import Settings
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.plugin_api import PluginContribution, ToolGroup
from personal_agent.plugins.core.system_prompt.sections import PromptProvider, PromptSection
from personal_agent.tools import build_write_artifact_tool

from .web import web_reader, web_search


def web_read_tools(settings: Settings, prompts: PromptCatalog) -> PluginContribution:
    return PluginContribution((ToolGroup((web_reader(settings, prompts),)),))


def artifact_tools(artifacts: ArtifactService, journal: ConversationRevisionStore,
                   prompts: PromptCatalog) -> PluginContribution:
    return PluginContribution((ToolGroup(
        (build_write_artifact_tool(artifacts, prompts=prompts),),
        durable=ArtifactWritePolicy(journal, prompts, artifacts), actions=FILE_ACTIONS,
    ),))


def web_search_tools(settings: Settings, prompts: PromptCatalog) -> PluginContribution:
    search = web_search(settings, prompts)
    return PluginContribution((ToolGroup((search,)),)) if search is not None else PluginContribution()


class FileToolsConfig(BaseModel, frozen=True, extra="forbid"):
    include_workspace: StrictBool = True


def file_tools(config: FileToolsConfig, reads: ArtifactReadContribution, matchers: list[TextMatcher],
               journal: ConversationRevisionStore, artifacts: ArtifactService,
               prompts: PromptCatalog, workspace: WorkspaceFileContribution | None) -> PluginContribution:
    groups = []
    providers = ()
    if config.include_workspace and workspace is not None:
        groups.append(ToolGroup(workspace.read_edit_definitions, step=workspace.handler, actions=FILE_ACTIONS,
                                child_grant=workspace.child_grant,
                                durable=WorkspaceEditPolicy(journal, prompts, workspace)))
        groups.append(ToolGroup(
            (workspace.write_definition,), step=workspace.write_handler, actions=FILE_ACTIONS,
            child_grant=workspace.child_grant, durable=WorkspaceWritePolicy(journal, prompts, workspace),
        ))
        guidance = PromptSection(prompts.get("workspace.write.guidance"),
                                 when=lambda context: WORKSPACE_WRITE in context.actions)
        providers = (PromptProvider((guidance,)),)
        if matchers:
            (matcher,) = matchers
            groups.append(ToolGroup(
                (workspace.search_definition(matcher),), step=workspace.search_handler,
                actions=FILE_ACTIONS, child_grant=workspace.child_grant,
            ))
    groups.append(ToolGroup(
        (artifact_reader(artifacts, prompts),), step=reads.read_handler, actions=FILE_ACTIONS,
        child_grant=lambda _source, _name, _args: True, result_reader=True,
    ))
    return PluginContribution(tuple(groups), prompt_providers=providers)
