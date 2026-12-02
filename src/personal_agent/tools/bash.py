"""Model-facing Bash execution through the governed Tool Port."""

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, tool
from pydantic import Field, TypeAdapter

from personal_agent.application.bash_execution.models import (
    BASH_SHARED_INPUTS_DIR, BASH_TEMP_DIR, BashArgs, BashForegroundArgs, BashJobAccepted, BashJobStatus, BashModel,
    BashToolResult, BashWorkspaceFileAction,
)
from personal_agent.application.bash_execution.service import BashExecutionService
from personal_agent.kernel.contracts.background import DeferredWorkRef, ParentTaskBinding
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.contracts.tool_result import ToolResultContract, ToolResultRendering, ToolResultView
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS
from personal_agent.tools.base import (
    ToolArtifact,
    ToolError,
    governance_extras,
    require_gateway_context,
    tool_success,
)


def _render_bash(result: BashToolResult) -> ToolResultRendering:
    return ToolResultRendering(
        inline_data=result.model_dump(mode="json", exclude={"stdout_preview", "stderr_preview"}),
        view=ToolResultView(text=result.shell_output()),
        uses_stream_limits=True,
    )


BASH_RESULT = ToolResultContract(
    BashToolResult.model_validate, _render_bash, renders_failure_data=True, definition_ref="bash-result.v1",
)
_BASH_RESULT_ADAPTER = TypeAdapter(BashToolResult | BashJobAccepted)


class _BashJobArgs(BashModel):
    job_ref: DeferredWorkRef = Field(description=DEFAULT_PROMPTS.get("bash_execution.background.job_ref").template)


def _background_result_contract(prompts: PromptCatalog) -> ToolResultContract:
    def render(result: BashToolResult | BashJobAccepted) -> ToolResultRendering:
        if isinstance(result, BashJobAccepted):
            return ToolResultRendering(inline_data=result.model_dump(mode="json"),
                                       view=ToolResultView(leading_text=prompts.render("bash_execution.background.accepted")))
        return _render_bash(result)

    return ToolResultContract(_BASH_RESULT_ADAPTER.validate_python, render, renders_failure_data=True,
                              definition_ref="bash-result.v2-background")


def build_bash_tool(
    service: BashExecutionService, *, prompts: PromptCatalog = DEFAULT_PROMPTS,
) -> BaseTool:
    workspace = service.profile.workspace
    if workspace is not None:
        tool_description = prompts.render(
            "bash_execution.shared_workspace", workspace_root=workspace.root, inputs_root=BASH_SHARED_INPUTS_DIR,
        )
    elif service.profile.persistent_bash:
        tool_description = prompts.render("bash_execution.persistent_bash", temp_dir=BASH_TEMP_DIR)
    elif service.profile.task_workspace is not None:
        tool_description = prompts.render("bash_execution.task_workspace", temp_dir=BASH_TEMP_DIR)
    else:
        tool_description = prompts.get("bash_execution.description").template
    if service.background_enabled:
        tool_description += "\n\n" + prompts.render("bash_execution.background.description")

    @tool(
        "bash",
        description=tool_description,
        args_schema=BashArgs if service.background_enabled else BashForegroundArgs,
        response_format="content_and_artifact",
        extras={"strict": False, "result_contract": (
            _background_result_contract(prompts) if service.background_enabled else BASH_RESULT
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
        workspace_file: BashWorkspaceFileAction | None = None,
        run_in_background: bool = False,
    ):
        context = require_gateway_context(config, prompts=prompts)
        if context.accepted_request_digest is None:
            raise PermissionError(prompts.render('tools.bash.acceptance_missing'))
        try:
            result = service.execute(
                BashArgs.model_validate(
                    {"command": command, "description": description, "workdir": workdir,
                     "workspace_file": workspace_file, "run_in_background": run_in_background}, context=prompts,
                ),
                execution_scope=context.execution_scope,
                action_id=context.tool_call_id,
                request_digest=context.accepted_request_digest,
            )
        except TimeoutError as error:
            raise ToolError(str(error), kind="unrecoverable") from error
        if isinstance(result, BashJobAccepted):
            return prompts.render("bash_execution.background.accepted"), tool_success(result.model_dump(mode="json"))
        succeeded = result.receipt.status == "succeeded"
        return result.shell_output(), ToolArtifact(
            ok=succeeded,
            data=result.model_dump(mode="json"),
            evidence=[],
            error_kind=None if succeeded else "unrecoverable",
        )

    return bash


def build_bash_job_tools(
    service: BashExecutionService, *, prompts: PromptCatalog = DEFAULT_PROMPTS,
) -> tuple[BaseTool, ...]:
    if not service.background_enabled:
        return ()

    def render_status(result: BashJobStatus) -> ToolResultRendering:
        return ToolResultRendering(inline_data=result.model_dump(mode="json"))

    result_contract = ToolResultContract(BashJobStatus.model_validate, render_status, definition_ref="bash-job-status.v1")

    def parent(config: RunnableConfig) -> ParentTaskBinding:
        context = require_gateway_context(config, prompts=prompts)
        if not isinstance(context.origin, ModelToolOrigin):
            raise PermissionError(prompts.render("bash_execution.background.forbidden"))
        return service.parent_for(context.execution_scope)

    @tool("job_status", description=prompts.render("bash_execution.background.status"), args_schema=_BashJobArgs,
          extras={"result_contract": result_contract, **governance_extras(
              business_effect="read", concurrency="parallel", retry_safe=True, group="bash",
              permission_scope="bash:execute",
          )})
    def job_status(job_ref: DeferredWorkRef, config: RunnableConfig):
        return service.job_status(job_ref, parent=parent(config)).model_dump(mode="json")

    @tool("cancel_job", description=prompts.render("bash_execution.background.cancel"), args_schema=_BashJobArgs,
          extras={"result_contract": result_contract, **governance_extras(
              business_effect="may_write", concurrency="exclusive", retry_safe=True, group="bash",
              side_effects=("write_local",), permission_scope="bash:execute",
          )})
    def cancel_job(job_ref: DeferredWorkRef, config: RunnableConfig):
        return service.cancel_job(job_ref, parent=parent(config)).model_dump(mode="json")

    return job_status, cancel_job
