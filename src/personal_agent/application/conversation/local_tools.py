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
from personal_agent.kernel.prompts import DEFAULT_PROMPTS

from .context_materialization import GREP_FILE_CAPABILITY, READ_FILE_CAPABILITY
from .file_reading import ArtifactReadResult, ReadFileArguments, read_file_text
from .file_search import ArtifactSearchPort, GrepFileArguments, SourceSearchResult, grep_file_text
from .ports import InteractionArtifactPort


Args = TypeVar("Args", bound=BaseModel)
Result = TypeVar("Result", bound=BaseModel)


_ARTIFACT_READING = ToolGovernance(
    business_effect="read", concurrency="parallel", retry_safe=True,
    side_effects=("read_local",), permission_scope="artifact:read", timeout_seconds=None,
)


def _read_definition(
    name: str,
    args: type[Args],
    result: type[Result],
    execute: Callable[[Args, ToolGatewayContext], Result],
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
        return ToolArtifact(ok=True, data=execute(arguments, context).model_dump(mode="json"))

    return ToolDefinition(
        name=name, description=description, input_schema=schema, binding=binding, governance=_ARTIFACT_READING,
        validate_arguments=args.model_validate, execute=invoke, group=group, conversation_only=True,
        result_contract=result_contract,
    )


def _file_tools(
    artifacts: InteractionArtifactPort, matcher: ArtifactSearchPort | None, *, prompts: PromptCatalog,
) -> tuple[ToolDefinition, ...]:
    def snapshot(path: str, context: ToolGatewayContext) -> ArtifactTextSnapshot:
        principal = context.execution_scope.principal
        ref = resolve_artifact_file(path, context.allowed_resource_refs, principal=principal, prompts=prompts)
        return artifacts.read_snapshot(ref, principal=principal, owner=principal)

    def read(arguments: ReadFileArguments, context: ToolGatewayContext) -> ArtifactReadResult:
        return read_file_text(snapshot(arguments.file_path, context), arguments=arguments, prompts=prompts)

    reader = _read_definition(
        READ_FILE_CAPABILITY, ReadFileArguments, ArtifactReadResult, read,
        description=prompts.get("conversation.read_file.description").template,
    )
    if matcher is None:
        return (reader,)

    def grep(arguments: GrepFileArguments, context: ToolGatewayContext) -> SourceSearchResult:
        return grep_file_text(
            snapshot(arguments.file_path, context), arguments=arguments, matcher=matcher, prompts=prompts,
        )

    searcher = _read_definition(
        GREP_FILE_CAPABILITY, GrepFileArguments, SourceSearchResult, grep,
        description=prompts.get("conversation.grep_file.description").template,
    )
    return (reader, searcher)


def conversation_tool_definitions(
    *,
    artifact_port: InteractionArtifactPort | None,
    artifact_search: ArtifactSearchPort | None,
    prompts: PromptCatalog = DEFAULT_PROMPTS,
) -> tuple[ToolDefinition, ...]:
    return _file_tools(artifact_port, artifact_search, prompts=prompts) if artifact_port is not None else ()
