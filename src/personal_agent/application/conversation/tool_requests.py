"""Exact typed requests accepted before this conversation's durable tools run."""

from pydantic import BaseModel, ConfigDict

from personal_agent.application.artifacts.models import ArtifactWriteRequest, CreateArtifact, EditArtifact
from personal_agent.application.bash_execution.models import BASH_TEMP_DIR, BashArgs
from personal_agent.application.bash_execution.workspace_edit import workspace_edit_command, workspace_read_command
from personal_agent.application.text_edit import LiteralTextEdit
from personal_agent.capabilities.contracts.model import ModelActionDefinition, ModelToolBranch
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.tool import ToolBindingIdentity
from personal_agent.kernel.prompt_registry import PromptCatalog

CREATE_ARTIFACT_ACTION = "tool_create_artifact"
EDIT_ACTION = "tool_edit"
READ_FILE_ACTION = "tool_read_file"


class WriteArtifactArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    request: ArtifactWriteRequest


def local_tool_binding(name: str, input_schema: dict) -> ToolBindingIdentity:
    return ToolBindingIdentity(
        operation_id=name, branch_id="conversation",
        definition_digest=canonical_digest({"tool": name, "schema": input_schema}),
    )


def wants_workspace_file(definition: ModelActionDefinition, arguments: dict) -> bool:
    path = arguments.get("file_path")
    return (
        definition.name in {READ_FILE_ACTION, EDIT_ACTION}
        and isinstance(path, str)
        and path.startswith(f"{BASH_TEMP_DIR}/")
    )


def bind_tool_call(
    definition: ModelActionDefinition, payload: dict, *, prompts: PromptCatalog,
) -> tuple[ModelToolBranch, dict]:
    branches = definition.tool_branches
    if definition.name in {READ_FILE_ACTION, EDIT_ACTION}:
        workspace = wants_workspace_file(definition, payload)
        selected = [branch for branch in branches if branch.variant.startswith("workspace_") == workspace]
    else:
        selected = list(branches)
    if len(selected) != 1:
        raise ValueError("The requested tool branch was not declared for this model step")
    branch = selected[0]
    if branch.variant == "workspace_read":
        from .file_reading import ReadFileArguments

        request = workspace_read_command(**ReadFileArguments.model_validate(payload).model_dump(), prompts=prompts)
    elif branch.variant == "workspace_edit":
        request = workspace_edit_command(LiteralTextEdit.model_validate(payload), prompts=prompts)
    elif branch.variant == "artifact_edit":
        request = WriteArtifactArgs(request=EditArtifact(**payload, operation="edit"))
    elif branch.variant == "artifact_create":
        request = WriteArtifactArgs(request=CreateArtifact(**payload, operation="create"))
    else:
        return branch, payload
    return branch, request.model_dump(mode="json")


def decode_bash_call(function: dict[str, str], *, prompts: PromptCatalog) -> BashArgs:
    """Reconstruct the arguments for the original recorded workspace operation."""
    if function["name"] == EDIT_ACTION:
        return workspace_edit_command(LiteralTextEdit.model_validate_json(function["arguments"]), prompts=prompts)
    if function["name"] == READ_FILE_ACTION:
        from .file_reading import ReadFileArguments

        read = ReadFileArguments.model_validate_json(function["arguments"])
        return workspace_read_command(**read.model_dump(), prompts=prompts)
    return BashArgs.model_validate_json(function["arguments"], context=prompts)
