"""Model-facing Bash execution through the governed Tool Port."""


from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, tool
from pydantic import Field

from personal_agent.application.artifacts.models import artifact_file_path
from personal_agent.application.bash_execution.models import (
    BASH_JOB_LIST_DEFAULT_LIMIT,
    BASH_JOB_LIST_MAX_LIMIT,
    BashJobPage,
    BashJobStatus,
    BashJobSummary,
    BashModel,
    Digest,
)
from personal_agent.application.bash_execution.ports import JobControls
from personal_agent.kernel.contracts.background import DeferredWorkRef
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool_origin import ModelToolOrigin
from personal_agent.kernel.contracts.tool_result import (
    ToolResultContract,
    ToolResultRendering,
    model_result_contract,
)
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.kernel.prompts import DEFAULT_PROMPTS
from personal_agent.tools.base import (
    governance_extras,
    require_gateway_context,
    tool_success,
)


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


def build_job_tools(
    service: JobControls, *, prompts: PromptCatalog = DEFAULT_PROMPTS,
) -> tuple[BaseTool, BaseTool, BaseTool]:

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
        result = service.list(scope=execution_scope(config), limit=limit, cursor=cursor)
        return "", tool_success(result.model_dump(mode="json"))

    @tool(
        "job_output", description=prompts.render("bash_execution.background.output"), args_schema=_BashJobArgs,
        response_format="content_and_artifact", extras={"conversation_only": True, **read_governance,
            "result_contract": ToolResultContract(BashJobStatus.model_validate, _render_job_output,
                                                  definition_ref="bash-job-output.v1")},
    )
    def job_output(job_id: str, config: RunnableConfig):
        result = service.output(DeferredWorkRef(kind="job", id=job_id), scope=execution_scope(config))
        return "", tool_success(result.model_dump(mode="json"))

    @tool(
        "job_kill", description=prompts.render("bash_execution.background.kill"), args_schema=_BashJobArgs,
        response_format="content_and_artifact", extras={"conversation_only": True,
            "result_contract": model_result_contract(BashJobSummary.model_validate, definition_ref="bash-job-kill.v1"),
            **governance_extras(business_effect="may_write", concurrency="exclusive", retry_safe=True, group="bash",
                                side_effects=("write_local",), permission_scope="bash:execute")},
    )
    def job_kill(job_id: str, config: RunnableConfig):
        result = service.kill(DeferredWorkRef(kind="job", id=job_id), scope=execution_scope(config))
        return "", tool_success(result.model_dump(mode="json", exclude={"receipt", "notice", "unavailable_outputs"}))

    return job_list, job_output, job_kill
