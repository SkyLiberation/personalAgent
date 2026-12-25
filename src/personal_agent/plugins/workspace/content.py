"""Register web access and artifact creation and editing."""

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.ports import ConversationRevisionStore
from personal_agent.application.conversation.tools.artifacts import ArtifactWritePolicy
from personal_agent.kernel.config import Settings
from personal_agent.orchestration.plugin_api import PluginContribution, ToolGroup
from personal_agent.tools import build_write_artifact_tool

from .file_actions import FILE_ACTIONS
from .web import web_reader, web_search


def web_read_tools(settings: Settings) -> PluginContribution:
    return PluginContribution((ToolGroup((web_reader(settings),)),))


def artifact_tools(artifacts: ArtifactService, journal: ConversationRevisionStore) -> PluginContribution:
    return PluginContribution((ToolGroup(
        (build_write_artifact_tool(artifacts),),
        durable=ArtifactWritePolicy(journal, artifacts), actions=FILE_ACTIONS,
    ),))


def web_search_tools(settings: Settings) -> PluginContribution:
    search = web_search(settings)
    return PluginContribution((ToolGroup((search,)),)) if search is not None else PluginContribution()
