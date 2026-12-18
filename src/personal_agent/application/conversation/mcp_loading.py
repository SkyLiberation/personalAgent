"""Task-scoped projection of deployment-approved MCP catalogs."""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, Annotated, Iterable
from collections.abc import Callable

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.kernel.contracts.tool import ToolBindingIdentity
from personal_agent.kernel.mcp_names import mcp_loader_name
from personal_agent.kernel.prompt_registry import PromptCatalog

from personal_agent.plugins.core.system_prompt.sections import PromptContext, PromptProvider, PromptSection, PromptVariable

if TYPE_CHECKING:
    from .models import ActionObservation, DecisionFeedback, EffectiveCapabilities, EffectiveToolCapability
    from personal_agent.plugins.core.tools.step import ToolStepCall, ToolStepHandler

MCP_LOAD_BRANCH = "conversation_mcp_load"
MCP_LOAD_HANDLER = "mcp_load.v1"
MCP_DIRECTORY_DESCRIPTION_CHARS = 160


class MCPLoadArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    tools: tuple[Annotated[str, Field(min_length=1)], ...] = Field(min_length=1)

    @model_validator(mode="after")
    def require_unique_names(self) -> MCPLoadArguments:
        if len(self.tools) != len(set(self.tools)):
            raise ValueError("MCP load request contains duplicate names")
        return self


class MCPLoadReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    tools: tuple[ToolBindingIdentity, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def require_one_stable_source(self) -> MCPLoadReceipt:
        servers = {item.server_id for item in self.tools}
        names = {item.remote_name for item in self.tools}
        if (None in servers or len(servers) != 1 or None in names or len(names) != len(self.tools)
                or any(item != item.stable_contract() for item in self.tools)):
            raise ValueError("An MCP load receipt requires unique stable bindings from one source")
        return self

    @property
    def loader_name(self) -> str:
        return mcp_loader_name(self.tools[0].server_id)


class MCPToolDirectoryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str
    description: str


class MCPToolDirectory(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    loader_name: str
    tools: tuple[MCPToolDirectoryEntry, ...]
    selectable_bindings: tuple[ToolBindingIdentity, ...] = Field(exclude=True)


def _directory_description(description: str) -> str:
    first_line = description.strip().partition("\n")[0]
    return " ".join(first_line.split())[:MCP_DIRECTORY_DESCRIPTION_CHARS]


def project_on_demand_tools(
    tools: Iterable[EffectiveToolCapability], observations: Iterable[ActionObservation],
    *, prompts: PromptCatalog, allows: Callable[[str], bool],
) -> tuple[tuple[EffectiveToolCapability, ...], tuple[MCPToolDirectory, ...]]:
    from .models import EffectiveToolCapability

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
            name=name, description=prompts.get("mcp.load.description").template,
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
    def __init__(self, prompts: PromptCatalog) -> None:
        self._prompts = prompts

    def handler(self, current: Callable[[ToolStepCall], EffectiveCapabilities]) -> ToolStepHandler:
        from .models import ActionObservation
        from personal_agent.plugins.core.tools.step import ToolStepHandler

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
        from .models import EffectiveCapabilities

        exposed, directories = project_on_demand_tools(tools, observations, prompts=self._prompts, allows=allows)
        return EffectiveCapabilities(tools=exposed, mcp_directories=directories)

    def guidance(self) -> PromptProvider:
        def catalog(context: PromptContext) -> str:
            return "[" + ",".join(context.notes_for(MCP_LOAD_HANDLER)) + "]"

        section = PromptSection(
            self._prompts.get("mcp.load.catalog"), "context",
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
        from .models import DecisionFeedback

        return DecisionFeedback(
            action_id=call.action.action_id, action_name=call.action.tool_name,
            reason_code="mcp_load_selection_unavailable", message=self._prompts.get("mcp.load.rejected").template,
            repairable_fields=("arguments",), immutable_fields=("action_id", "tool_name"),
        )
