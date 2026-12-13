"""Project the selected catalog and publish scripts only to an enabled Bash environment."""

from functools import partial

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.ports import ConversationRevisionStore
from personal_agent.application.conversation.skill_tool import SkillToolContribution
from personal_agent.application.conversation.skills import SkillCatalog, publish_skill_scripts
from personal_agent.infra.skill_files import load_skill_catalog, read_skill_scripts
from personal_agent.kernel.config import Settings
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.tools.load_skill import build_load_skill_tool

from .bash_execution import InstalledBash
from .conversation_tools import PluginContribution, ToolGroup


def skill_service(
    catalog: SkillCatalog | None,
    *,
    settings: Settings,
    bash: InstalledBash,
    journal: ConversationRevisionStore,
    artifacts: ArtifactService,
    prompts: PromptCatalog,
) -> SkillToolContribution | None:
    if "skills" not in settings.plugins.enabled:
        return None
    script_input_root = bash.script_input_root
    if catalog is None and settings.skill_root is not None:
        catalog = load_skill_catalog(settings.skill_root)
    if catalog is None:
        return None
    publish = None
    if catalog.available and script_input_root is not None:
        publish = partial(
            publish_skill_scripts, input_root=script_input_root, read_scripts=read_skill_scripts, artifacts=artifacts
        )
    return SkillToolContribution(catalog, publish, journal=journal, prompts=prompts)


def skill_tools(skills: SkillToolContribution | None, prompts: PromptCatalog) -> PluginContribution:
    if skills is None:
        return PluginContribution()
    definitions = (build_load_skill_tool(skills.catalog, prompts=prompts),) if skills.catalog.available else ()
    return PluginContribution((ToolGroup(definitions, step=skills.handler if definitions else None,
                                         guidance=skills.guidance),))
