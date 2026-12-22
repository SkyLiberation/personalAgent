"""Task-visible MCP directory and committed selection identities."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

from personal_agent.kernel.contracts.tool import ToolBindingIdentity
from personal_agent.kernel.mcp_names import mcp_loader_name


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
