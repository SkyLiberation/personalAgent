"""Task-scoped projection of deployment-approved MCP catalogs."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from typing import Annotated, Iterable

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from personal_agent.application.conversation.models import (
    ActionObservation,
    DecisionFeedback,
    EffectiveCapabilities,
    EffectiveToolCapability,
)
from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.mcp import (
    MCPLoadReceipt,
    MCPToolDirectory,
    MCPToolDirectoryEntry,
)
from personal_agent.kernel.contracts.tool import ToolBindingIdentity
from personal_agent.kernel.mcp_names import mcp_loader_name
from personal_agent.kernel.contracts.prompt import PromptSpec
from personal_agent.plugins.core.system_prompt.sections import (
    PromptContext,
    PromptProvider,
    PromptSection,
    PromptVariable,
)
from personal_agent.plugins.core.tools.step import ToolStepCall, ToolStepHandler

MCP_LOAD_BRANCH = "conversation_mcp_load"
MCP_LOAD_HANDLER = "mcp_load.v1"
MCP_DIRECTORY_DESCRIPTION_CHARS = 160


LOAD_DESCRIPTION = 'Select the tools needed for this task by exact name from the current directory. Successful selections are callable starting on the next step.'
UNAVAILABLE = 'This selection is unavailable. Use the current directory and its loader to submit unique, exact tool names.'
TOOL_DIRECTORY = PromptSpec('mcp.load.catalog', 'v1-en.1', """## MCP tools available to load this step
Select needed tools with their listed loader. The service supplies the descriptions to identify its tools.
<mcp_tools>
{catalog}
</mcp_tools>""")


class MCPLoadArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    tools: tuple[Annotated[str, Field(min_length=1)], ...] = Field(min_length=1)

    @model_validator(mode="after")
    def require_unique_names(self) -> MCPLoadArguments:
        if len(self.tools) != len(set(self.tools)):
            raise ValueError("MCP load request contains duplicate names")
        return self


def _directory_description(description: str) -> str:
    first_line = description.strip().partition("\n")[0]
    return " ".join(first_line.split())[:MCP_DIRECTORY_DESCRIPTION_CHARS]


def project_on_demand_tools(
    tools: Iterable[EffectiveToolCapability], observations: Iterable[ActionObservation],
    *, allows: Callable[[str], bool],
) -> tuple[tuple[EffectiveToolCapability, ...], tuple[MCPToolDirectory, ...]]:

    loaded = {
        selection
        for observation in observations
        if observation.status == "succeeded" and observation.mcp_load_receipt is not None
        for selection in observation.mcp_load_receipt.tools
    }
    available = []
    by_server: dict[str, list[EffectiveToolCapability]] = defaultdict(list)
    for tool in tools:
        binding = tool.binding
        if tool.tool_loading != "on-demand":
            available.append(tool)
        elif binding is not None and binding.server_id is not None and binding.remote_name is not None:
            by_server[binding.server_id].append(tool)
    directories = []
    for server_id, entries in sorted(by_server.items()):
        entries = sorted(entries, key=lambda tool: tool.binding.remote_name)
        pending = []
        for entry in entries:
            if entry.binding.stable_contract() in loaded:
                available.append(entry)
            else:
                pending.append(entry)
        if not pending:
            continue
        name = mcp_loader_name(server_id)
        if not allows(name):
            continue
        selectable = tuple(entry.binding for entry in entries)
        directory = MCPToolDirectory(loader_name=name, tools=tuple(
            MCPToolDirectoryEntry(name=entry.binding.remote_name,
                                  description=_directory_description(entry.description))
            for entry in pending
        ), selectable_bindings=selectable)
        directories.append(directory)
        available.append(EffectiveToolCapability(
            name=name, description=LOAD_DESCRIPTION,
            input_schema=MCPLoadArguments.model_json_schema(), strict=False,
            read_only=True, planning_safe=True, safely_retryable=True,
            handler_key=MCP_LOAD_HANDLER,
            step_note=directory.model_dump_json().replace("<", "\\u003c"),
            binding=ToolBindingIdentity(
                operation_id=name, branch_id=MCP_LOAD_BRANCH, server_id=server_id,
                definition_digest=canonical_digest([
                    binding.stable_contract().model_dump(mode="json") for binding in selectable
                ]),
                generation=canonical_digest([binding.generation for binding in selectable]),
                source_instance=selectable[0].source_instance,
            ),
        ))
    return tuple(available), tuple(directories)


def select_mcp_tools(
    directory: MCPToolDirectory, arguments: MCPLoadArguments,
) -> MCPLoadReceipt | None:
    entries = {binding.remote_name: binding for binding in directory.selectable_bindings}
    if not set(arguments.tools) <= entries.keys():
        return None
    return MCPLoadReceipt(tools=tuple(entries[name].stable_contract() for name in arguments.tools))


class MCPToolLoading:
    def handler(self, current: Callable[[ToolStepCall], EffectiveCapabilities]) -> ToolStepHandler:

        def admit(call: ToolStepCall) -> DecisionFeedback | None:
            return self._unavailable(call) if self._receipt(call, current(call)) is None else None

        def execute(call: ToolStepCall) -> ActionObservation | DecisionFeedback:
            selection = self._receipt(call, current(call))
            if selection is None:
                return self._unavailable(call)
            return ActionObservation(
                kind="tool_result", action_id=call.action.action_id, capability_id=call.action.tool_name,
                status="succeeded", evidence_eligible=False, mcp_load_receipt=selection,
                payload={"loaded_tools": [item.remote_name for item in selection.tools]},
            )

        return ToolStepHandler(MCP_LOAD_HANDLER, admit=admit, execute=execute, local=True)

    def project(self, tools: Iterable[EffectiveToolCapability], observations: Iterable[ActionObservation],
                allows: Callable[[str], bool]) -> EffectiveCapabilities:

        exposed, directories = project_on_demand_tools(tools, observations, allows=allows)
        return EffectiveCapabilities(tools=exposed, mcp_directories=directories)

    def guidance(self) -> PromptProvider:
        def catalog(context: PromptContext) -> str:
            return "[" + ",".join(context.notes_for(MCP_LOAD_HANDLER)) + "]"

        section = PromptSection(
            TOOL_DIRECTORY, "context",
            variables=(PromptVariable("catalog", catalog),),
            when=lambda context: bool(context.notes_for(MCP_LOAD_HANDLER)),
        )
        return PromptProvider((section,))

    @staticmethod
    def _receipt(call: ToolStepCall, capabilities: EffectiveCapabilities) -> MCPLoadReceipt | None:
        action = call.action
        if not any(tool.name == action.tool_name and tool.binding is not None and tool.binding.accepts_recorded(action.binding)
                   for tool in capabilities.tools):
            return None
        directory = next((item for item in capabilities.mcp_directories if item.loader_name == action.tool_name), None)
        if directory is None:
            return None
        try:
            arguments = MCPLoadArguments.model_validate(action.arguments)
        except ValidationError:
            return None
        return select_mcp_tools(directory, arguments)

    def _unavailable(self, call: ToolStepCall) -> DecisionFeedback:

        return DecisionFeedback(
            action_id=call.action.action_id, action_name=call.action.tool_name,
            reason_code="mcp_load_selection_unavailable", message=UNAVAILABLE,
            repairable_fields=("arguments",), immutable_fields=("action_id", "tool_name"),
        )
