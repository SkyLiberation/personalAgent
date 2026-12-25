"""Expose an installed skill catalog and a read-only named loading action."""

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, ConfigDict

from personal_agent.application.conversation.skills import (
    LOAD_SKILL_CAPABILITY, LoadedSkill, SkillCatalog, SkillName,
)
from personal_agent.kernel.contracts.tool_result import ToolResultContract, ToolResultRendering, ToolResultView
from personal_agent.tools.base import (
    governance_extras, require_gateway_context, tool_failure, tool_response, tool_success,
)

SKILLS_LOADED_TEXT = """Loaded skill `{skill_name}`. Follow the full instructions below. When a rule has a default and an exception, check the user's actual words against the stated conditions. Use the default unless the request supplies evidence for the exception.

<skill_instructions>
{instructions}
</skill_instructions>"""

SKILLS_LOAD_DESCRIPTION = (
    "Load a skill's full instructions by its exact name in the current step's catalog. If the "
    'user names a skill or the task clearly matches its summary, call this tool on its own '
    'before related task actions, then follow the loaded instructions.'
)

SKILLS_UNKNOWN_TEXT = 'This skill is unavailable. Check its exact name in the current session skill catalog.'


class LoadSkillArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: SkillName


def build_load_skill_tool(catalog: SkillCatalog) -> BaseTool:
    def render_skill(result: LoadedSkill) -> ToolResultRendering:
        identity = result.model_dump(mode="json", exclude={"instructions"})
        text = SKILLS_LOADED_TEXT.format(skill_name=result.name, instructions=result.instructions)
        return ToolResultRendering(
            inline_data=identity, offloaded_data=identity, offload_body=result.instructions,
            view=ToolResultView(text=text, native_only=True),
        )

    @tool(
        LOAD_SKILL_CAPABILITY,
        description=SKILLS_LOAD_DESCRIPTION,
        args_schema=LoadSkillArgs,
        response_format="content_and_artifact",
        extras=governance_extras(
            business_effect="read", concurrency="parallel", retry_safe=True, group="skills",
            side_effects=("read_local",), permission_scope="skills:read",
        ),
    )
    def load_skill(name: str, config: RunnableConfig):
        context = require_gateway_context(config)
        result = catalog.load(name, context.execution_scope, source_platform=context.source_platform)
        if result is None:
            return tool_response(tool_failure(SKILLS_UNKNOWN_TEXT))
        return tool_response(tool_success(result.model_dump(mode="json")))

    load_skill.extras = {
        **(load_skill.extras or {}),
        "result_contract": ToolResultContract(LoadedSkill, render_skill, definition_ref="load-skill-result.v1"),
    }
    return load_skill
