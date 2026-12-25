"""The Skill catalog and post-load behavior for a Conversation tool step."""

from collections.abc import Callable
from typing import Any

from personal_agent.application.bash_execution.models import BashWorkspaceFile
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope

from .models import ActionObservation, EffectiveToolCapability, InteractionTrace
from .ports import ConversationRevisionStore
from .resource_projection import loaded_skill_workspace_files
from .skills import LOAD_SKILL_CAPABILITY, InstalledSkill, LoadedSkill, PublishedSkillScripts, SkillCatalog, render_skill_summaries
from personal_agent.plugins.core.system_prompt.sections import PromptContext, PromptProvider, PromptSection, PromptVariable
from personal_agent.plugins.core.tools.step import ToolPresentation, ToolStepCall, ToolStepHandler
from personal_agent.kernel.contracts.prompt import PromptSpec

SKILLS_CATALOG_TEXT = PromptSpec('skills.catalog', 'v1-en.1', """## Skills available in this session
<available_skills>
{catalog}
</available_skills>""")

SKILLS_REPEAT_NOTICE = PromptSpec('skills.repeat_notice', 'skill-repeat-v1-en.1', (
    '[Runtime repeat-call reminder] You have loaded skill `{skill_name}` {count} times in a row '
    'with identical arguments. Review the latest result first. If work remains, choose a next '
    'action that advances the task. If you have enough information, deliver the result.'
))

SKILLS_RESOURCE_BASE_TEXT = PromptSpec('skills.resource_base', 'skill-resources-v1-en.1', """<skill_resources>
The read-only skill resource directory in Bash is `{path}`. Resolve relative `scripts/` paths from the instructions against this directory. Call `tool_bash` when the task requires it.
</skill_resources>""")

SKILLS_SCRIPTS_UNAVAILABLE_TEXT = (
    "The skill's packaged scripts could not be prepared for Bash. Check its installed scripts/ "
    'paths, file types, and input size.'
)


SkillScriptPublisher = Callable[[InstalledSkill, ExecutionScope, tuple[BashWorkspaceFile, ...]], PublishedSkillScripts | None]
SKILL_TOOL_HANDLER = "skill_load.v1"


class SkillToolContribution:
    def __init__(self, catalog: SkillCatalog, scripts: SkillScriptPublisher | None, *,
                 journal: ConversationRevisionStore) -> None:
        self.catalog = catalog
        self._scripts = scripts
        self._journal = journal

    @property
    def handler(self) -> ToolStepHandler:
        return ToolStepHandler(SKILL_TOOL_HANDLER, tool_names=frozenset({LOAD_SKILL_CAPABILITY}), project=self.project,
                               present=self.present, repeatable_in_batch=True, history_feedback=self.repeat_feedback)

    def repeat_feedback(self) -> Callable[[ActionObservation | None], str | None]:
        last = None
        count = 0

        def read(observation: ActionObservation | None) -> str | None:
            nonlocal last, count
            skill = observation.loaded_skill if observation is not None else None
            name = skill.name if skill is not None else None
            if name != last:
                last, count = name, 0
            if name is not None:
                count += 1
                if count in (3, 5, 8):
                    return SKILLS_REPEAT_NOTICE.render(skill_name=name, count=count)
            return None

        return read

    def scope_digest(self, principal: AuthenticatedPrincipal, session_id: str, *, source_platform: str) -> str | None:
        return self.catalog.scope_digest(principal, session_id, source_platform=source_platform)

    def project(self, tool: EffectiveToolCapability, trace: InteractionTrace, source_platform: str
                ) -> EffectiveToolCapability | None:
        visible = self.catalog.visible(trace.principal, trace.session_id, source_platform=source_platform)
        return tool.model_copy(update={"step_note": render_skill_summaries(visible)}) if visible else None

    def guidance(self) -> PromptProvider:
        def catalog(context: PromptContext) -> str:
            (summary,) = context.notes_for(SKILL_TOOL_HANDLER)
            return summary

        section = PromptSection(
            SKILLS_CATALOG_TEXT, "context",
            variables=(PromptVariable("catalog", catalog),),
            when=lambda context: bool(context.notes_for(SKILL_TOOL_HANDLER)),
        )
        versions = [SKILLS_REPEAT_NOTICE.version]
        if self._scripts is not None:
            versions.append(SKILLS_RESOURCE_BASE_TEXT.version)
        return PromptProvider((section,), related_versions=tuple(versions), when=lambda context: not context.member)

    def present(self, call: ToolStepCall, result: dict[str, Any]) -> ToolPresentation:
        if not result.get("ok"):
            return ToolPresentation(result)
        try:
            if result["ok"] is not True:
                raise ValueError("Invalid skill result status")
            loaded = LoadedSkill.model_validate(result.get("data"))
            if loaded.name != call.action.arguments.get("name"):
                raise ValueError("The loaded skill does not match the admitted name")
            trace = self._journal.get(call.scope.turn_id)
            skill = self.catalog.resolve_loaded(loaded, call.scope, source_platform=call.source_platform)
            scripts = None
            if self._scripts is not None and trace.bash_profile_digest is not None:
                scripts = self._scripts(skill, call.scope, loaded_skill_workspace_files(trace, self._journal))
        except (OSError, RuntimeError, ValueError):
            return ToolPresentation({
                "ok": False, "error": SKILLS_SCRIPTS_UNAVAILABLE_TEXT,
                "error_kind": "unrecoverable", "data": None, "evidence": [],
            })
        return ToolPresentation(
            result, fallback_data=loaded.model_dump(mode="json", exclude={"instructions"}),
            text_prefix=SKILLS_RESOURCE_BASE_TEXT.render(path=scripts.resource_base) if scripts else None,
            skill_scripts=scripts,
        )
