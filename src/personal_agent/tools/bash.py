"""Model-facing Bash execution through the governed Tool Port."""

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, tool
from pydantic import Field, TypeAdapter

from personal_agent.application.artifacts.models import artifact_file_path
from personal_agent.application.bash_execution.models import (
    BASH_JOB_LIST_DEFAULT_LIMIT, BASH_JOB_LIST_MAX_LIMIT, BASH_SHARED_INPUTS_DIR, BASH_TEMP_DIR, BashArgs,
    BashForegroundArgs, BashJobAccepted, BashJobPage, BashJobStatus, BashJobSummary, BashModel, BashToolResult,
    BashWorkspaceFileAction, Digest,
)
from personal_agent.application.bash_execution.service import BashExecutionService
from personal_agent.kernel.contracts.background import DeferredWorkRef
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.contracts.tool_result import (
    ToolResultContract, ToolResultRendering, ToolResultView, model_result_contract,
)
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
    job_id: Digest = Field(description=DEFAULT_PROMPTS.get("bash_execution.background.job_id").template)


class _BashJobListArgs(BashModel):
    limit: int = Field(default=BASH_JOB_LIST_DEFAULT_LIMIT, ge=1, le=BASH_JOB_LIST_MAX_LIMIT)
    cursor: int | None = Field(default=None, ge=1, description=DEFAULT_PROMPTS.get(
        "bash_execution.background.cursor").template)


def _render_job_output(result: BashJobStatus) -> ToolResultRendering:
    data = result.model_dump(mode="json", exclude={"notice": True, "receipt": {"program_ref", "input_manifest_ref"}})
    if result.receipt is not None:
        for stream, ref in (("stdout", result.receipt.stdout_ref), ("stderr", result.receipt.stderr_ref)):
            if ref is not None:
                data["receipt"][f"{stream}_file_path"] = artifact_file_path(ref)
    return ToolResultRendering(inline_data=data)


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

    def execution_scope(config: RunnableConfig) -> ExecutionScope:
        context = require_gateway_context(config, prompts=prompts)
        if not isinstance(context.origin, ModelToolOrigin):
            raise PermissionError(prompts.render("bash_execution.background.forbidden"))
        return context.execution_scope

    read_governance = governance_extras(
        business_effect="read", concurrency="parallel", retry_safe=True, group="bash", permission_scope="bash:execute",
    )

    @tool(
        "job_list", description=prompts.render("bash_execution.background.list"), args_schema=_BashJobListArgs,
        response_format="content_and_artifact", extras={"conversation_only": True, "strict": False, **read_governance,
            "result_contract": model_result_contract(BashJobPage.model_validate, definition_ref="bash-job-page.v1")},
    )
    def job_list(config: RunnableConfig, limit: int = BASH_JOB_LIST_DEFAULT_LIMIT, cursor: int | None = None):
        result = service.job_list(execution_scope=execution_scope(config), limit=limit, cursor=cursor)
        return "", tool_success(result.model_dump(mode="json"))

    @tool(
        "job_output", description=prompts.render("bash_execution.background.output"), args_schema=_BashJobArgs,
        response_format="content_and_artifact", extras={"conversation_only": True, **read_governance,
            "result_contract": ToolResultContract(BashJobStatus.model_validate, _render_job_output,
                                                  definition_ref="bash-job-output.v1")},
    )
    def job_output(job_id: str, config: RunnableConfig):
        result = service.job_output(DeferredWorkRef(kind="job", id=job_id), execution_scope=execution_scope(config))
        return "", tool_success(result.model_dump(mode="json"))

    @tool(
        "job_kill", description=prompts.render("bash_execution.background.kill"), args_schema=_BashJobArgs,
        response_format="content_and_artifact", extras={"conversation_only": True,
            "result_contract": model_result_contract(BashJobSummary.model_validate, definition_ref="bash-job-kill.v1"),
            **governance_extras(business_effect="may_write", concurrency="exclusive", retry_safe=True, group="bash",
                                side_effects=("write_local",), permission_scope="bash:execute")},
    )
    def job_kill(job_id: str, config: RunnableConfig):
        result = service.job_kill(DeferredWorkRef(kind="job", id=job_id), execution_scope=execution_scope(config))
        return "", tool_success(result.model_dump(mode="json", exclude={"receipt", "notice", "unavailable_outputs"}))

    return job_list, job_output, job_kill
