"""Mount content operations in stable model order and bind file sources."""

from pydantic import BaseModel, StrictBool

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.artifact_read_tool import (
    ArtifactReadContribution,
)
from personal_agent.application.conversation.file_tools import FILE_ACTIONS
from personal_agent.application.conversation.local_tools import (
    artifact_reader,
    artifact_searcher,
)
from personal_agent.application.conversation.ports import ConversationRevisionStore
from personal_agent.application.conversation.tools.artifacts import ArtifactWritePolicy
from personal_agent.application.conversation.tools.workspace import WorkspaceEditPolicy
from personal_agent.application.conversation.workspace_file_tools import (
    WorkspaceFileContribution,
)
from personal_agent.application.workspace.files import WorkspaceFiles
from personal_agent.capabilities.events import CapabilityEvents
from personal_agent.infra.artifact_ripgrep import RipgrepArtifactSearch
from personal_agent.infra.workspace.files import LocalWorkspaceFiles
from personal_agent.kernel.config import Settings
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.plugin_api import PluginContribution, ToolGroup
from personal_agent.orchestration.workspace_sandbox import WorkspaceSandbox
from personal_agent.plugins.execution.bash import InstalledBash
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


def workspace_files(settings: Settings, journal: ConversationRevisionStore, prompts: PromptCatalog,
                    sandbox: WorkspaceSandbox, events: CapabilityEvents,
                    bash: InstalledBash) -> WorkspaceFileContribution | None:
    if "files" not in settings.root_plugins or not sandbox.deployment.bindings:
        return None
    return WorkspaceFileContribution(
        files=WorkspaceFiles(LocalWorkspaceFiles(settings.data_dir / "workspace_observations.sqlite3"), events),
        policies=sandbox.policies, journal=journal, directory=sandbox.file_directory,
        prompts=prompts, before_edit=bash.lifecycle.before_edit,
    )


class FileToolsConfig(BaseModel, frozen=True, extra="forbid"):
    include_workspace: StrictBool = True


def file_tools(config: FileToolsConfig, reads: ArtifactReadContribution,
               journal: ConversationRevisionStore, artifacts: ArtifactService,
               prompts: PromptCatalog, workspace: WorkspaceFileContribution | None) -> PluginContribution:
    groups = []
    if config.include_workspace and workspace is not None:
        groups.append(ToolGroup(tuple(workspace.definitions), step=workspace.handler, actions=FILE_ACTIONS,
                                durable=WorkspaceEditPolicy(journal, prompts, workspace)))
    groups.append(ToolGroup(
        (artifact_reader(artifacts, prompts),), step=reads.read_handler, actions=FILE_ACTIONS,
        child_grant=lambda _source, _name, _args: True, result_reader=True,
    ))
    return PluginContribution(tuple(groups))


def file_search_tools(reads: ArtifactReadContribution, artifacts: ArtifactService,
                      prompts: PromptCatalog) -> PluginContribution:
    search = artifact_searcher(artifacts, RipgrepArtifactSearch(prompts=prompts), prompts)
    return PluginContribution((ToolGroup(
        (search,), step=reads.search_handler, actions=FILE_ACTIONS,
        child_grant=lambda _source, _name, _args: True, result_reader=True,
    ),))
