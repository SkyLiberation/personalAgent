"""Model-facing file operations over already visible Artifact and workspace targets."""

from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import dataclass
from itertools import combinations
from typing import Any

from personal_agent.application.artifacts.models import (
    ARTIFACT_FILE_ROOT, TOOL_OUTPUT_ROOT, ArtifactResourceItem, CreateArtifact, EditArtifact,
    artifact_file_path, supports_text_snapshot,
)
from personal_agent.application.text_edit import LiteralTextEdit
from personal_agent.application.workspace.files import WORKSPACE_EDIT, WORKSPACE_GREP, WORKSPACE_READ, WORKSPACE_WRITE
from personal_agent.capabilities.contracts.model import (
    ModelActionDefinition, ModelToolBranch, ToolBranchKey, ToolPathRoot,
)
from personal_agent.kernel.llm_schemas import strictify_schema
from personal_agent.kernel.prompt_registry import PromptCatalog

from .context_materialization import GREP_FILE_CAPABILITY, READ_FILE_CAPABILITY
from .file_search import GrepFileArguments
from .file_reading import ReadFileArguments
from .models import EffectiveToolCapability
from personal_agent.plugins.core.tools.requests import ActionProjection, ToolRequestCompiler, WriteArtifactArgs, project_tool_action, project_tool_branch


_CREATE_ACTION = "tool_create_artifact"
_EDIT_ACTION = "tool_edit"
_WRITE_ACTION = "tool_write"
_READ_ACTION = "tool_read_file"
_GREP_ACTION = "tool_grep_file"
_ARTIFACT_ROOT = f"{ARTIFACT_FILE_ROOT}/"
_ARTIFACT_READ_ROOTS = (_ARTIFACT_ROOT, f"{TOOL_OUTPUT_ROOT}/")
_BRANCH_NOT_DECLARED = "The requested tool branch was not declared for this model step"


def attachment_address(resource: ArtifactResourceItem,
                       definitions: tuple[ModelActionDefinition, ...] | None) -> str | None:
    if not supports_text_snapshot(resource.content_type):
        return None
    address = artifact_file_path(resource.resource_ref)
    if definitions is None or any(
        definition.name in {_READ_ACTION, _GREP_ACTION} and address.startswith(root)
        for definition in definitions for branch in definition.tool_branches for root in branch.path_roots
    ):
        return address
    return None


@dataclass(frozen=True, slots=True)
class FileToolSource:
    key: ToolBranchKey
    target_name: str
    roots: tuple[ToolPathRoot, ...] | None
    compile_request: ToolRequestCompiler

    def project(self, target: EffectiveToolCapability) -> ModelToolBranch:
        return project_tool_branch(target, key=self.key, path_roots=self.roots if self.roots is not None else target.file_roots)


def _preserve_arguments(payload: dict[str, Any], _prompts: PromptCatalog) -> dict[str, Any]:
    return payload


def _compile_artifact_create(payload: dict[str, Any], _prompts: PromptCatalog) -> dict[str, Any]:
    return WriteArtifactArgs(request=CreateArtifact(**payload, operation="create")).model_dump(mode="json")


def _compile_artifact_edit(payload: dict[str, Any], _prompts: PromptCatalog) -> dict[str, Any]:
    return WriteArtifactArgs(request=EditArtifact(**payload, operation="edit")).model_dump(mode="json")


_FILE_SOURCES = {
    _READ_ACTION: (
        FileToolSource("artifact_read.v1", READ_FILE_CAPABILITY, _ARTIFACT_READ_ROOTS, _preserve_arguments),
        FileToolSource("workspace_read.v1", WORKSPACE_READ, None, _preserve_arguments),
    ),
    _GREP_ACTION: (
        FileToolSource("artifact_search.v1", GREP_FILE_CAPABILITY, _ARTIFACT_READ_ROOTS, _preserve_arguments),
        FileToolSource("workspace_search.v1", WORKSPACE_GREP, None, _preserve_arguments),
    ),
    _WRITE_ACTION: (FileToolSource("workspace_write.v1", WORKSPACE_WRITE, None, _preserve_arguments),),
    _CREATE_ACTION: (
        FileToolSource("artifact_create.v1", "write_artifact", (), _compile_artifact_create),
    ),
    _EDIT_ACTION: (
        FileToolSource("artifact_edit.v1", "write_artifact", (_ARTIFACT_ROOT,), _compile_artifact_edit),
        FileToolSource("workspace_edit.v1", WORKSPACE_EDIT, None, _preserve_arguments),
    ),
}


def role_file_tools(available: tuple[str, ...]) -> dict[str, tuple[str, ...]]:
    """A role selects the same file operations as a model, within its preset's grants."""
    tools = {name: (name,) for name in available}
    for action in (_READ_ACTION, _GREP_ACTION):
        sources = _FILE_SOURCES[action]
        names = tuple(source.target_name for source in sources if source.target_name in available)
        if names:
            for name in names:
                del tools[name]
            tools[sources[0].target_name] = names
    return tools


def _branches(
    action_name: str, targets: dict[str, EffectiveToolCapability],
) -> tuple[ModelToolBranch, ...]:
    branches = tuple(
        source.project(targets[source.target_name]) for source in _FILE_SOURCES[action_name]
        if source.target_name in targets and (source.roots is not None or targets[source.target_name].file_roots)
    )
    roots = tuple(root for branch in branches for root in branch.path_roots)
    if any(left.startswith(right) or right.startswith(left) for left, right in combinations(roots, 2)):
        raise ValueError(f"Overlapping file path roots for {action_name}")
    return branches


def _path_pattern(roots: tuple[str, ...]) -> str:
    return f"^(?:{'|'.join(re.escape(root) for root in roots)})[^\\x00-\\x1f]+$"


def _create_definition(
    branches: tuple[ModelToolBranch, ...], *, prompts: PromptCatalog,
) -> ModelActionDefinition:
    schema = CreateArtifact.model_json_schema()
    del schema["properties"]["operation"]
    schema["required"] = [field for field in schema["required"] if field != "operation"]
    return ModelActionDefinition(
        name=_CREATE_ACTION,
        kind="tool",
        target_name=branches[0].target_name,
        description=prompts.get("artifact.create_action.description").template,
        input_schema=strictify_schema(schema),
        tool_branches=branches,
    )


def _edit_definition(
    branches: tuple[ModelToolBranch, ...], *, workspace: bool, prompts: PromptCatalog,
) -> ModelActionDefinition:
    schema = LiteralTextEdit.model_json_schema()
    roots = tuple(root for branch in branches for root in branch.path_roots)
    schema["properties"]["file_path"]["pattern"] = _path_pattern(roots)
    for name, field in schema["properties"].items():
        field["description"] = prompts.get(f"artifact.edit_action.field.{name}").template
    description = prompts.render("artifact.edit_action.description", paths=", ".join(roots))
    if workspace:
        description += " " + prompts.get("artifact.edit_action.workspace_guard").template
    return ModelActionDefinition(
        name=_EDIT_ACTION,
        kind="tool",
        target_name=branches[0].target_name,
        description=description,
        input_schema=schema,
        strict=False,
        tool_branches=branches,
    )


def project_file_actions(
    capabilities: tuple[EffectiveToolCapability, ...], prompts: PromptCatalog,
) -> tuple[dict[str, ModelActionDefinition], tuple[ModelActionDefinition, ...]]:
    """Replace physical file declarations in place and append facade-only actions."""
    targets = {capability.name: capability for capability in capabilities}
    definitions: dict[str, ModelActionDefinition] = {}
    additional = []
    for name, wire_name in ((READ_FILE_CAPABILITY, _READ_ACTION), (GREP_FILE_CAPABILITY, _GREP_ACTION)):
        capability = targets.get(name)
        branches = _branches(wire_name, targets)
        if not branches:
            continue
        roots = tuple(root for branch in branches for root in branch.path_roots)
        arguments = ReadFileArguments if wire_name == _READ_ACTION else GrepFileArguments
        schema = deepcopy(capability.input_schema) if capability is not None else arguments.model_json_schema()
        schema["properties"]["file_path"]["pattern"] = _path_pattern(roots)
        suffix = " " + prompts.get("artifact.edit_action.workspace_read").template if (
            wire_name == _READ_ACTION and any(branch.target_name == WORKSPACE_READ for branch in branches)
        ) else ""
        if capability is not None:
            definitions[name] = project_tool_action(
                capability, schema=schema, branches=branches,
                description=prompts.localize_metadata(capability.description) + suffix,
            )
        else:
            additional.append(ModelActionDefinition(
                name=wire_name, kind="tool", target_name=branches[0].target_name,
                description=prompts.get(f"conversation.{name}.description").template + suffix,
                input_schema=strictify_schema(schema), tool_branches=branches,
            ))

    if write := _branches(_WRITE_ACTION, targets):
        capability = targets[WORKSPACE_WRITE]
        schema = deepcopy(capability.input_schema)
        fields = schema["properties"]
        fields["file_path"]["pattern"] = _path_pattern(write[0].path_roots)
        for name, field in fields.items():
            field["description"] = prompts.render(f"workspace.write.{name}")
        definitions[WORKSPACE_WRITE] = project_tool_action(
            capability, schema=schema, branches=write, description=capability.description,
        )
    if create := _branches(_CREATE_ACTION, targets):
        definitions[create[0].target_name] = _create_definition(create, prompts=prompts)
    edit = _branches(_EDIT_ACTION, targets)
    if edit:
        additional.append(_edit_definition(
            edit, workspace=any(branch.target_name == WORKSPACE_EDIT for branch in edit), prompts=prompts,
        ))
    return definitions, tuple(additional)


def _declared_source(action_name: str, branch: ModelToolBranch) -> FileToolSource:
    for source in _FILE_SOURCES.get(action_name, ()):
        if (branch.key == source.key
                and (branch.path_roots == source.roots if source.roots is not None else bool(branch.path_roots))
                and branch.target_name == source.target_name
                and branch.binding.operation_id == source.target_name):
            return source
    raise ValueError(_BRANCH_NOT_DECLARED)


def select_file_source(
    definition: ModelActionDefinition, payload: dict[str, Any],
) -> tuple[ModelToolBranch, ToolRequestCompiler]:
    path = payload.get("file_path")
    selected: list[tuple[ModelToolBranch, ToolRequestCompiler]] = []
    for branch in definition.tool_branches:
        source = _declared_source(definition.name, branch)
        if not branch.path_roots or (isinstance(path, str) and any(
            path.startswith(root) and len(path) > len(root) for root in branch.path_roots
        )):
            selected.append((branch, source.compile_request))
    if len(selected) != 1:
        raise ValueError(_BRANCH_NOT_DECLARED)
    return selected[0]


FILE_ACTIONS = ActionProjection(project_file_actions, select_file_source, "file_path")
