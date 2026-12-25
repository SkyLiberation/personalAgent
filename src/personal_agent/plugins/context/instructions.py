"""Trusted preset instructions and step-local clock projection."""

from datetime import timedelta, timezone
from hashlib import sha256
from pathlib import Path

from pydantic import BaseModel, Field

from personal_agent.kernel.contracts.prompt import PromptSpec
from personal_agent.orchestration.plugin_api import PluginContribution
from personal_agent.plugins.core.system_prompt.sections import (
    PromptContext,
    PromptProvider,
    PromptSection,
    PromptVariable,
)


class PersonaConfig(BaseModel, frozen=True, extra="forbid"):
    instructions: str = Field(pattern=r"\S", repr=False)


class InstructionsConfig(BaseModel, frozen=True, extra="forbid"):
    path: Path
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class TimeConfig(BaseModel, frozen=True, extra="forbid"):
    utc_offset_minutes: int = Field(default=0, strict=True, ge=-720, le=840)


def _instructions(source: str, text: str) -> PluginContribution:
    digest = sha256(text.encode("utf-8")).hexdigest()
    block = PromptSpec(name=source, version=f"{source}.{digest}", template=text)
    return PluginContribution(prompt_providers=(PromptProvider((PromptSection(block),)),))


def persona(config: PersonaConfig) -> PluginContribution:
    return _instructions("persona", config.instructions)


def agent_instructions(config: InstructionsConfig) -> PluginContribution:
    # Only the deployment selects this snapshot. Never discover files from an active workspace.
    path = config.path
    if not path.is_absolute() or path.name not in {"AGENTS.md", "CLAUDE.md"} or not path.is_file():
        raise ValueError("项目指令须指定 AGENTS.md 或 CLAUDE.md 的绝对文件路径")
    data = path.read_bytes()
    if sha256(data).hexdigest() != config.sha256:
        raise ValueError("项目指令与部署指定的文件摘要不符")
    return _instructions("agent-instructions", data.decode("utf-8-sig"))


def time_context(config: TimeConfig) -> PluginContribution:
    zone = timezone(timedelta(minutes=config.utc_offset_minutes))
    spec = PromptSpec('conversation.context.step_time', 'v1-step-time-en.1', 'This step started at {timestamp} (including UTC offset).')

    def timestamp(context: PromptContext) -> str:
        if context.reserved_at is None:
            raise ValueError("本步尚未登记开始时间")
        return context.reserved_at.astimezone(zone).isoformat(timespec="seconds")

    section = PromptSection(spec, "context", variables=(PromptVariable("timestamp", timestamp),))
    return PluginContribution(prompt_providers=(PromptProvider((section,)),))
