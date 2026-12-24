"""Conversation-only tool definitions backed by the owning Application Ports."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from typing import TypeVar

from pydantic import BaseModel

from personal_agent.application.artifacts.models import ArtifactTextSnapshot, resolve_artifact_file
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.tool import (
    ToolArtifact, ToolBindingIdentity, ToolDefinition, ToolGovernance,
)
from personal_agent.kernel.contracts.tool_result import model_result_contract
from personal_agent.kernel.contracts.tool_runtime import ToolGatewayContext
from personal_agent.kernel.prompt_registry import PromptCatalog

from .context_materialization import READ_FILE_CAPABILITY
from .file_reading import ArtifactReadResult, ReadFileArguments, read_file_text
from .ports import InteractionArtifactPort
from .source_reading import FilePathArguments


Args = TypeVar("Args", bound=FilePathArguments)
Result = TypeVar("Result", bound=BaseModel)


_ARTIFACT_READING = ToolGovernance(
    business_effect="read", concurrency="parallel", retry_safe=True,
    side_effects=("read_local",), permission_scope="artifact:read", timeout_seconds=None,
)


def artifact_text_tool(
    artifacts: InteractionArtifactPort,
    prompts: PromptCatalog,
    name: str,
    args: type[Args],
    result: type[Result],
    execute: Callable[[ArtifactTextSnapshot, Args], Result],
    *,
    description: str,
) -> ToolDefinition[Args, Result]:
    group = "files_and_artifacts"
    schema = args.model_json_schema()
    result_contract = model_result_contract(result.model_validate, definition_ref=f"{name}-result.v1")
    binding = ToolBindingIdentity(
        operation_id=name, branch_id="conversation",
        definition_digest=canonical_digest({
            "name": name, "description": description, "schema": schema, "group": group,
            "governance": asdict(_ARTIFACT_READING), "result_contract": result_contract.definition_ref,
        }),
    )

    def invoke(arguments: Args, context: ToolGatewayContext) -> ToolArtifact:
        principal = context.execution_scope.principal
        ref = resolve_artifact_file(
            arguments.file_path, context.allowed_resource_refs, principal=principal, prompts=prompts,
        )
        snapshot = artifacts.read_snapshot(ref, principal=principal, owner=principal)
        return ToolArtifact(ok=True, data=execute(snapshot, arguments).model_dump(mode="json"))

    return ToolDefinition(
        name=name, description=description, input_schema=schema, binding=binding, governance=_ARTIFACT_READING,
        validate_arguments=args.model_validate, execute=invoke, group=group, conversation_only=True,
        result_contract=result_contract,
    )


def artifact_reader(artifacts: InteractionArtifactPort, prompts: PromptCatalog) -> ToolDefinition:
    def read(snapshot: ArtifactTextSnapshot, arguments: ReadFileArguments) -> ArtifactReadResult:
        return read_file_text(snapshot, arguments=arguments, prompts=prompts)

    return artifact_text_tool(
        artifacts, prompts, READ_FILE_CAPABILITY, ReadFileArguments, ArtifactReadResult, read,
        description=prompts.get("conversation.read_file.description").template,
    )
