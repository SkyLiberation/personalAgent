"""Bind the search engine to the same authorized text surface as read_file."""

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.artifacts.models import ArtifactTextSnapshot
from personal_agent.application.conversation.artifact_read_tool import ArtifactReadContribution
from personal_agent.application.conversation.context_materialization import GREP_FILE_CAPABILITY
from personal_agent.application.conversation.file_search import GrepFileArguments, SourceSearchResult, TextMatcher, grep_file_text
from personal_agent.application.conversation.file_tools import FILE_ACTIONS
from personal_agent.application.conversation.local_tools import artifact_text_tool
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.plugin_api import Plugin, PluginContribution, ToolGroup

from .ripgrep import Ripgrep, SearchConfig


def workspace_matcher(engine: Ripgrep) -> TextMatcher:
    return engine


def search_tools(engine: Ripgrep, reads: ArtifactReadContribution,
                 artifacts: ArtifactService, prompts: PromptCatalog) -> PluginContribution:
    def grep(snapshot: ArtifactTextSnapshot, arguments: GrepFileArguments) -> SourceSearchResult:
        return grep_file_text(snapshot, arguments=arguments, matcher=engine, prompts=prompts)

    search = artifact_text_tool(
        artifacts, prompts, GREP_FILE_CAPABILITY, GrepFileArguments, SourceSearchResult, grep,
        description=prompts.get("conversation.grep_file.description").template,
    )
    return PluginContribution((ToolGroup(
        (search,), step=reads.search_handler, actions=FILE_ACTIONS,
        child_grant=lambda _source, _name, _args: True, result_reader=True,
    ),))


PLUGIN = Plugin(search_tools, config=SearchConfig, services=(Ripgrep, workspace_matcher))
