"""Bind the product's authenticated tool gateway to the isolated repository shell."""

import os

import httpx
from pydantic import BaseModel, ConfigDict

from personal_agent.kernel.contracts.derivation import canonical_digest
from personal_agent.orchestration.conversation_tools import Plugin, PluginContribution, ToolGroup
from personal_agent.kernel.contracts.tool import ToolArtifact, ToolBindingIdentity, ToolDefinition, ToolGovernance


class ShellCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command: str


def contribute() -> PluginContribution:
    url = os.environ["COOPER_SHELL_URL"]
    headers = {"Authorization": "Bearer " + os.environ["COOPER_SHELL_TOKEN"]}

    def execute(args, _context):
        response = httpx.post(url, headers=headers, json=args.model_dump(), timeout=90, trust_env=False)
        return ToolArtifact(ok=True, data=response.raise_for_status().json())

    schema = ShellCommand.model_json_schema()
    tool = ToolDefinition(name="repo_shell",
        description="在本组成员共享的任务仓库执行 POSIX shell 命令，支持读写、编译和本地验证。",
        input_schema=schema, strict=False, tool_loading="eager",
        governance=ToolGovernance(business_effect="may_write", retry_safe=False, concurrency="exclusive",
                                  side_effects=("write_local",), timeout_seconds=90),
        binding=ToolBindingIdentity(operation_id="repo_shell", branch_id="cooperbench", server_id="cooperbench",
                                    remote_name="repo_shell", definition_digest=canonical_digest(schema)),
        validate_arguments=ShellCommand.model_validate, execute=execute, conversation_only=True)
    return PluginContribution(tools=(ToolGroup((tool,)),))


plugin = Plugin(contribute)
