"""The Skill catalog and post-load behavior for a Conversation tool step."""

from collections.abc import Callable
from typing import Any

from personal_agent.application.bash_execution.models import BashWorkspaceFile
from personal_agent.capabilities.contracts.model import ModelActionDefinition
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope
from personal_agent.kernel.contracts.tool import ConversationToolProfile
from personal_agent.kernel.prompt_registry import PromptCatalog

from .models import EffectiveCapabilities, EffectiveToolCapability, InteractionTrace
from .ports import ConversationRevisionStore
from .resource_projection import loaded_skill_workspace_files
from .skills import LOAD_SKILL_CAPABILITY, InstalledSkill, LoadedSkill, PublishedSkillScripts, SkillCatalog, render_skill_summaries
from .tool_step import ToolPresentation, ToolStepCall, ToolStepHandler


SkillScriptPublisher = Callable[[InstalledSkill, ExecutionScope, tuple[BashWorkspaceFile, ...]], PublishedSkillScripts | None]
SKILL_TOOL_HANDLER = "skill_load.v1"


class SkillToolContribution:
    def __init__(self, catalog: SkillCatalog, scripts: SkillScriptPublisher | None, *,
                 journal: ConversationRevisionStore, profile: ConversationToolProfile,
                 prompts: PromptCatalog) -> None:
        self._catalog = catalog
        self._scripts = scripts
        self._journal = journal
        self._profile = profile
        self._prompts = prompts

    @property
    def handler(self) -> ToolStepHandler:
        return ToolStepHandler(SKILL_TOOL_HANDLER, tool_names=frozenset({LOAD_SKILL_CAPABILITY}), project=self.project,
                               present=self.present, repeatable_in_batch=True)

    def scope_digest(self, principal: AuthenticatedPrincipal, session_id: str, *, source_platform: str) -> str | None:
        return self._catalog.scope_digest(principal, session_id, source_platform=source_platform)

    def project(self, tool: EffectiveToolCapability, trace: InteractionTrace, source_platform: str
                ) -> EffectiveToolCapability | None:
        visible = self._catalog.visible(trace.principal, trace.session_id, source_platform=source_platform)
        return tool.model_copy(update={"step_note": render_skill_summaries(visible)}) if visible else None

    def guidance(self, capabilities: EffectiveCapabilities, actions: tuple[ModelActionDefinition, ...]) -> tuple[str, tuple[str, ...]]:
        summaries = next((tool.step_note for tool in capabilities.tools if tool.handler_key == SKILL_TOOL_HANDLER), "")
        content = ""
        versions = []
        if summaries and any(branch.handler_key == SKILL_TOOL_HANDLER for action in actions for branch in action.tool_branches):
            prompt = self._prompts.get("skills.catalog")
            content = prompt.render(catalog=summaries)
            versions.append(prompt.version)
        versions.append(self._prompts.get("skills.repeat_notice").version)
        if self._scripts is not None:
            versions.append(self._prompts.get("skills.resource_base").version)
        return content, tuple(versions)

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
            skill = self._catalog.resolve_loaded(loaded, call.scope, source_platform=call.source_platform)
            scripts = None
            if self._scripts is not None and trace.bash_profile_digest is not None and self._profile.enables("bash"):
                scripts = self._scripts(skill, call.scope, loaded_skill_workspace_files(trace, self._journal))
        except (OSError, RuntimeError, ValueError):
            return ToolPresentation({
                "ok": False, "error": self._prompts.get("skills.scripts_unavailable").template,
                "error_kind": "unrecoverable", "data": None, "evidence": [],
            })
        return ToolPresentation(
            result, fallback_data=loaded.model_dump(mode="json", exclude={"instructions"}),
            text_prefix=self._prompts.render("skills.resource_base", path=scripts.resource_base) if scripts else None,
            skill_scripts=scripts,
        )
