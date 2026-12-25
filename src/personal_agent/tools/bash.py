"""Model-facing Bash execution through the governed Tool Port."""

from dataclasses import dataclass

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, tool
from pydantic import TypeAdapter

from personal_agent.application.bash_execution.models import (
    BashArgs,
    BashBackgroundShellArgs,
    BashJobAccepted,
    BashShellArgs,
    BashToolResult,
)
from personal_agent.application.bash_execution.ports import BashJobSubmission
from personal_agent.application.bash_execution.service import BashExecutionService
from personal_agent.kernel.contracts.tool_result import (
    ToolResultContract,
    ToolResultRendering,
    ToolResultView,
)
from personal_agent.tools.base import (
    ToolArtifact,
    ToolError,
    governance_extras,
    require_gateway_context,
    tool_success,
)

BASH_EXECUTION_BACKGROUND_ACCEPTED_TEXT = 'Background Bash job accepted.'


def _render_bash(result: BashToolResult) -> ToolResultRendering:
    return ToolResultRendering(
        inline_data=result.model_dump(mode="json", exclude={"stdout_preview", "stderr_preview"}),
        view=ToolResultView(text=result.shell_output()),
        uses_stream_limits=True,
    )


BASH_RESULT = ToolResultContract(
    BashToolResult, _render_bash, renders_failure_data=True, definition_ref="bash-result.v1",
)
_BASH_RESULT_ADAPTER = TypeAdapter(BashToolResult | BashJobAccepted)


def _background_result_contract() -> ToolResultContract:
    def render(result: BashToolResult | BashJobAccepted) -> ToolResultRendering:
        if isinstance(result, BashJobAccepted):
            return ToolResultRendering(inline_data=result.model_dump(mode="json"),
                                       view=ToolResultView(leading_text=BASH_EXECUTION_BACKGROUND_ACCEPTED_TEXT))
        return _render_bash(result)

    return ToolResultContract(_BASH_RESULT_ADAPTER, render, renders_failure_data=True,
                              definition_ref="bash-result.v2-background")


@dataclass(frozen=True, slots=True)
class BashTool:
    tool: BaseTool
    model_arguments: type[BashShellArgs]


def build_bash_tool(
    service: BashExecutionService, *, description: str, jobs: BashJobSubmission | None,
) -> BashTool:
    @tool(
        "bash",
        description=description,
        args_schema=BashArgs if jobs is not None else BashShellArgs,
        response_format="content_and_artifact",
        extras={"strict": False, "result_contract": (
            _background_result_contract() if jobs is not None else BASH_RESULT
        ), **governance_extras(
            business_effect="may_write", concurrency="exclusive", retry_safe=False, group="bash",
            side_effects=("write_local", "external_network") if service.profile.allow_network else ("write_local",),
            permission_scope="bash:execute",
            timeout_seconds=None,
            max_retries=0,
        )},
    )
    def bash(
        command: str,
        description: str,
        config: RunnableConfig,
        workdir: str = ".",
        run_in_background: bool = False,
    ):
        context = require_gateway_context(config)
        if context.accepted_request_digest is None:
            raise PermissionError('The Bash execution request has no accepted record.')
        try:
            result = service.execute(
                BashArgs.model_validate(
                    {"command": command, "description": description, "workdir": workdir,
                     "run_in_background": run_in_background},
                ),
                execution_scope=context.execution_scope, jobs=jobs,
                action_id=context.tool_call_id,
                request_digest=context.accepted_request_digest,
            )
        except TimeoutError as error:
            raise ToolError(str(error), kind="unrecoverable") from error
        if isinstance(result, BashJobAccepted):
            return BASH_EXECUTION_BACKGROUND_ACCEPTED_TEXT, tool_success(result.model_dump(mode="json"))
        succeeded = result.receipt.status == "succeeded"
        return result.shell_output(), ToolArtifact(
            ok=succeeded,
            data=result.model_dump(mode="json"),
            evidence=[],
            error_kind=None if succeeded else "unrecoverable",
        )

    return BashTool(bash, BashBackgroundShellArgs if jobs is not None else BashShellArgs)
