"""Project visible tools into native declarations and bind their dispatch branches."""

from __future__ import annotations

from collections.abc import Callable, Mapping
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
    from personal_agent.application.conversation.models import EffectiveCapabilities, EffectiveToolCapability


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
    description: str,
    schema: dict[str, Any] | None = None,
) -> ModelActionDefinition:
    schema = deepcopy(capability.input_schema) if schema is None else schema
    return ModelActionDefinition(
        name=capability.wire_name or (capability.name if capability.name.startswith("mcp__")
              else model_tool_wire_name(f"tool_{capability.name}")),
        kind="tool",
        target_name=capability.name,
        description=description,
        input_schema=strictify_schema(schema) if capability.strict else schema,
        strict=capability.strict,
        model_integer_string_fields=capability.model_integer_string_fields,
        tool_branches=branches,
    )


def _localize_action(action: ModelActionDefinition, prompts: PromptCatalog) -> ModelActionDefinition:
    """Remote descriptions and nested schemas belong to the server, even in an English session."""
    branches = action.tool_branches
    if len(branches) == 1 and branches[0].binding.remote_name is not None:
        return action
    return action.model_copy(update={
        "description": prompts.localize_metadata(action.description),
        "input_schema": prompts.localize_schema(action.input_schema),
    })


def _with_tool_guidance(
    action: ModelActionDefinition, tools: Mapping[str, EffectiveToolCapability], prompts: PromptCatalog,
) -> ModelActionDefinition:
    """Only advertise guarantees that hold across the entire exposed operation."""
    targets = tuple(tools[branch.target_name] for branch in action.tool_branches)
    if not targets:
        raise ValueError("业务工具声明缺少执行分支")
    notes = [
        prompts.get(f"conversation.context.policy.{key}").template
        for key, applies in (
            ("read_only", all(t.read_only for t in targets)),
            ("planning_safe", all(t.planning_safe for t in targets)),
            ("safe_retry", all(t.safely_retryable for t in targets)),
            ("verified_artifact", all(t.emits_verified_artifact for t in targets)),
        ) if applies
    ]
    if not notes:
        return action
    guidance = " · ".join(notes)
    description = f"{action.description}\n{guidance}" if action.description else guidance
    return action.model_copy(update={"description": description})


def project_test_mode_tools(definitions: tuple[ModelActionDefinition, ...], *,
                            enabled: bool) -> tuple[ModelActionDefinition, ...]:
    if not enabled:
        return definitions
    return tuple(action for action in definitions if action.control is None and action.kind != "answer_result")


def build_model_action_definitions(
    capabilities: EffectiveCapabilities,
    *,
    projections: Mapping[str, ActionProjection],
    control_actions: tuple[ModelActionDefinition, ...] = (),
    answer_actions: tuple[ModelActionDefinition, ...] = (),
    prompts: PromptCatalog,
    repeatable_tools: frozenset[str] = frozenset(),
) -> tuple[ModelActionDefinition, ...]:
    """Project visible business operations and typed control actions."""
    definitions: list[ModelActionDefinition] = []
    replacements = {}
    additional = []
    for owner in dict.fromkeys(projections.values()):
        targets = tuple(tool for tool in capabilities.tools if projections.get(tool.name) is owner)
        if not targets:
            continue
        actions, extra = owner.checked(targets, prompts, repeatable_tools)
        replacements.update(actions)
        additional.extend(extra)
    for capability in capabilities.tools:
        if capability.name in projections:
            if capability.name in replacements:
                definitions.append(replacements[capability.name])
            continue
        definitions.append(
            project_tool_action(
                capability, description=capability.description,
                branches=(project_tool_branch(capability, repeatable=capability.name in repeatable_tools),),
            ),
        )
    definitions.extend(additional)
    tools = {tool.name: tool for tool in capabilities.tools}
    definitions = [_with_tool_guidance(_localize_action(action, prompts), tools, prompts)
                   for action in definitions]
    definitions.extend(_localize_action(action, prompts) for action in control_actions)
    definitions.extend(_localize_action(action, prompts) for action in answer_actions)
    names = [definition.name for definition in definitions]
    if len(names) != len(set(names)):
        raise ValueError("model action wire-name collision")
    return tuple(definitions)
