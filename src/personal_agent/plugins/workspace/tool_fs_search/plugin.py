"""Bind the search engine to the same authorized text surface as read_file."""

from pydantic import BaseModel, Field, StrictBool

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.artifacts.models import ArtifactTextSnapshot
from personal_agent.application.conversation.artifact_read_tool import ArtifactReadContribution
from personal_agent.application.conversation.context_materialization import GREP_FILE_CAPABILITY
from personal_agent.application.conversation.file_search import GrepFileArguments, SourceSearchResult, grep_file_text
from personal_agent.application.conversation.local_tools import artifact_text_tool
from personal_agent.application.conversation.workspace_file_tools import WorkspaceFileContribution
from personal_agent.application.workspace.files import WORKSPACE_GREP
from personal_agent.kernel.contracts.prompt import PromptSpec
from personal_agent.plugins.core.system_prompt.sections import PromptProvider, PromptSection
from personal_agent.orchestration.plugin_api import Plugin, PluginContribution, ToolGroup

from ..file_actions import FILE_ACTIONS, SEARCH_DESCRIPTION
from .ripgrep import Ripgrep


SEARCH_GUIDANCE = PromptSection(
    PromptSpec("files.search", "v1", (
        "To search one known text file within tool_grep_file's declared paths, use tool_grep_file "
        "instead of shell grep or rg."
    )),
    when=lambda ctx: "bash" in ctx.actions and bool(ctx.actions & {GREP_FILE_CAPABILITY, WORKSPACE_GREP}),
)


class SearchConfig(BaseModel, frozen=True, extra="forbid"):
    include_workspace: StrictBool = True
    timeout_ms: int = Field(default=30_000, strict=True, gt=0, le=2**31 - 1)
    raw_output_max_bytes: int = Field(default=20_000_000, strict=True, gt=0)


def search_tools(config: SearchConfig, reads: ArtifactReadContribution, artifacts: ArtifactService,
                 workspace: WorkspaceFileContribution | None) -> PluginContribution:
    engine = Ripgrep(timeout_ms=config.timeout_ms, raw_output_max_bytes=config.raw_output_max_bytes)

    def grep(snapshot: ArtifactTextSnapshot, arguments: GrepFileArguments) -> SourceSearchResult:
        return grep_file_text(snapshot, arguments=arguments, matcher=engine)

    search = artifact_text_tool(
        artifacts, GREP_FILE_CAPABILITY, GrepFileArguments, SourceSearchResult, grep,
        description=SEARCH_DESCRIPTION,
    )
    groups = []
    if config.include_workspace and workspace is not None:
        groups.append(ToolGroup(
            (workspace.search_definition(engine),), step=workspace.search_handler,
            actions=FILE_ACTIONS, child_grant=workspace.child_grant,
        ))
    groups.append(ToolGroup(
        (search,), step=reads.search_handler, actions=FILE_ACTIONS,
        child_grant=lambda _source, _name, _args: True, result_reader=True,
    ))
    return PluginContribution(tuple(groups), prompt_providers=(PromptProvider((SEARCH_GUIDANCE,)),))


PLUGIN = Plugin(search_tools, config=SearchConfig)
