"""Expose an installed skill catalog and a read-only named loading action."""

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, ConfigDict

from personal_agent.application.conversation.skills import (
    LOAD_SKILL_CAPABILITY, LoadedSkill, SkillCatalog, SkillName,
)
from personal_agent.kernel.contracts.tool_result import ToolResultContract, ToolResultRendering, ToolResultView
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.tools.base import (
    governance_extras, require_gateway_context, tool_failure, tool_response, tool_success,
)


class LoadSkillArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: SkillName


def build_load_skill_tool(catalog: SkillCatalog, *, prompts: PromptCatalog) -> BaseTool:
    def render_skill(result: LoadedSkill) -> ToolResultRendering:
        identity = result.model_dump(mode="json", exclude={"instructions"})
        text = prompts.render("skills.loaded", skill_name=result.name, instructions=result.instructions)
        return ToolResultRendering(
            inline_data=identity, offloaded_data=identity, offload_body=result.instructions,
            view=ToolResultView(text=text, native_only=True),
        )

    @tool(
        LOAD_SKILL_CAPABILITY,
        description=prompts.get("skills.load_description").template,
        args_schema=LoadSkillArgs,
        response_format="content_and_artifact",
        extras=governance_extras(
            business_effect="read", concurrency="parallel", retry_safe=True, group="skills",
            side_effects=("read_local",), permission_scope="skills:read",
        ),
    )
    def load_skill(name: str, config: RunnableConfig):
        context = require_gateway_context(config, prompts=prompts)
        result = catalog.load(name, context.execution_scope, source_platform=context.source_platform)
        if result is None:
            return tool_response(tool_failure(prompts.render("skills.unknown")), prompts=prompts)
        return tool_response(tool_success(result.model_dump(mode="json")), prompts=prompts)

    load_skill.extras = {
        **(load_skill.extras or {}),
        "result_contract": ToolResultContract(LoadedSkill.model_validate, render_skill, definition_ref="load-skill-result.v1"),
    }
    return load_skill
