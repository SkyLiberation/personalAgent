"""Project the selected catalog and publish scripts only to an enabled Bash environment."""

from functools import partial

from personal_agent.application.conversation.agent_events import PromptExtension
from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.ports import ConversationRevisionStore
from personal_agent.application.conversation.contributions import ParentServices
from personal_agent.application.conversation.skill_tool import SkillToolContribution
from personal_agent.application.conversation.skills import SkillCatalog, SkillProvider, WebAccount, publish_skill_scripts
from personal_agent.infra.skill_files import load_bundled_skills, load_web_skills, read_skill_scripts
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.tools.load_skill import build_load_skill_tool

from .bash_execution import InstalledBash
from .conversation_tools import PluginContribution, ToolGroup


def bundled_skills(settings: Settings) -> SkillProvider:
    return load_bundled_skills(settings.skill_root) if settings.skill_root is not None else SkillProvider(())


def web_skills(settings: Settings, account: WebAccount | None) -> SkillProvider:
    return load_web_skills(account, settings.skill_scopes) if account is not None else SkillProvider(())


def skill_service(
    providers: list[SkillProvider],
    *,
    bash: InstalledBash,
    binding: AgentPreset,
    journal: ConversationRevisionStore,
    artifacts: ArtifactService,
    prompts: PromptCatalog,
) -> SkillToolContribution | None:
    if not any(provider.libraries for provider in providers):
        return None
    script_input_root = bash.script_input_root if "bash" in binding.plugins and binding.tools.allows_bash else None
    catalog = SkillCatalog(providers)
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
    return PluginContribution(
        tools=(ToolGroup(definitions, step=skills.handler if definitions else None),),
        hooks=(PromptExtension(skills.guidance),),
        parent=ParentServices(skill_tools=skills),
    )
