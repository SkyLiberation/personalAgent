"""Conversation model-tool binding metadata and accepted Artifact write arguments."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict

from personal_agent.application.artifacts.models import ArtifactWriteRequest
from personal_agent.capabilities.contracts.model import (
    ModelActionDefinition,
    ModelToolBranch,
    ToolBranchKey,
    ToolPathRoot,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.tool import ToolBindingIdentity
from personal_agent.kernel.llm_schemas import model_tool_wire_name, strictify_schema
from personal_agent.kernel.prompt_registry import PromptCatalog

if TYPE_CHECKING:
    from personal_agent.application.conversation.models import EffectiveToolCapability


DIRECT_BRANCH: ToolBranchKey = "direct.v1"
ToolRequestCompiler = Callable[[dict[str, Any], PromptCatalog], dict[str, Any]]


@dataclass(frozen=True, slots=True, eq=False)
class ActionProjection:
    """Groups sharing this instance contribute targets to the same model actions."""

    project: Callable[[tuple[EffectiveToolCapability, ...], PromptCatalog],
                      tuple[dict[str, ModelActionDefinition], tuple[ModelActionDefinition, ...]]]
    select: Callable[[ModelActionDefinition, dict[str, Any]], tuple[ModelToolBranch, ToolRequestCompiler]]
    binding_field: str

    def checked(self, targets: tuple[EffectiveToolCapability, ...], prompts: PromptCatalog,
                repeatable: frozenset[str]) -> tuple[dict[str, ModelActionDefinition], tuple[ModelActionDefinition, ...]]:
        """A projection may change the wire schema, never the target's dispatch contract."""
        visible = {tool.name: tool for tool in targets}
        actions, extra = self.project(targets, prompts)
        if not actions.keys() <= visible.keys():
            raise ValueError("工具投影超出本步骤可见范围")
        for action in (*actions.values(), *extra):
            if (action.kind != "tool" or action.control is not None or action.target_name not in visible
                    or not action.tool_branches):
                raise ValueError("工具投影必须绑定可见操作")
            for branch in action.tool_branches:
                target = visible.get(branch.target_name)
                if target is None or branch != project_tool_branch(
                    target, key=branch.key, path_roots=branch.path_roots, repeatable=branch.target_name in repeatable,
                ):
                    raise ValueError("工具分支与本步骤授权不一致")
        return actions, extra


class WriteArtifactArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    request: ArtifactWriteRequest


def project_tool_branch(
    capability: EffectiveToolCapability,
    *,
    key: ToolBranchKey = DIRECT_BRANCH,
    path_roots: tuple[ToolPathRoot, ...] = (),
    repeatable: bool = False,
) -> ModelToolBranch:
    return ModelToolBranch(
        key=key,
        target_name=capability.name,
        binding=capability.binding or ToolBindingIdentity(
            operation_id=capability.name,
            branch_id="conversation",
            definition_digest=canonical_digest({"tool": capability.name, "schema": capability.input_schema}),
        ),
        concurrency=capability.concurrency,
        deduplicate=capability.read_only and capability.safely_retryable and not repeatable,
        read_only=capability.read_only,
        safely_retryable=capability.safely_retryable,
        planning_safe=capability.planning_safe,
        path_roots=path_roots,
        handler_key=capability.handler_key,
    )


def project_tool_action(
    capability: EffectiveToolCapability,
    *,
    branches: tuple[ModelToolBranch, ...],
    prompts: PromptCatalog,
    schema: dict[str, Any] | None = None,
    description_suffix: str = "",
) -> ModelActionDefinition:
    description = prompts.localize_metadata(capability.description) + description_suffix
    schema = deepcopy(capability.input_schema) if schema is None else schema
    return ModelActionDefinition(
        name=capability.wire_name or (capability.name if capability.name.startswith("mcp__")
              else model_tool_wire_name(f"tool_{capability.name}")),
        kind="tool",
        target_name=capability.name,
        description=prompts.render("conversation.model_action.tool_description", description=description),
        input_schema=strictify_schema(schema) if capability.strict else schema,
        strict=capability.strict,
        model_integer_string_fields=capability.model_integer_string_fields,
        tool_branches=branches,
    )
