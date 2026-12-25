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
from personal_agent.tools.base import (
    governance_extras,
    require_gateway_context,
    tool_success,
)
from personal_agent.application.bash_execution.background import BASH_EXECUTION_BACKGROUND_FORBIDDEN_TEXT


class _BashJobArgs(BashModel):
    job_id: Digest = Field(description="The job_ref.id from a background Bash acceptance receipt or job_list.")


class _BashJobListArgs(BashModel):
    limit: int = Field(default=BASH_JOB_LIST_DEFAULT_LIMIT, ge=1, le=BASH_JOB_LIST_MAX_LIMIT)
    cursor: int | None = Field(default=None, ge=1, description="Use next_cursor from the previous page unchanged. Omit it on the first request.")


def _render_job_output(result: BashJobStatus) -> ToolResultRendering:
    data = result.model_dump(mode="json", exclude={"notice": True, "receipt": {"program_ref", "input_manifest_ref"}})
    if result.receipt is not None:
        for stream, ref in (("stdout", result.receipt.stdout_ref), ("stderr", result.receipt.stderr_ref)):
            if ref is not None:
                data["receipt"][f"{stream}_file_path"] = artifact_file_path(ref)
    return ToolResultRendering(inline_data=data)


def build_job_tools(
    service: JobControls,
) -> tuple[BaseTool, BaseTool, BaseTool]:

    def execution_scope(config: RunnableConfig) -> ExecutionScope:
        context = require_gateway_context(config)
        if not isinstance(context.origin, ModelToolOrigin):
            raise PermissionError(BASH_EXECUTION_BACKGROUND_FORBIDDEN_TEXT)
        return context.execution_scope

    read_governance = governance_extras(
        business_effect="read", concurrency="parallel", retry_safe=True, group="bash", permission_scope="bash:execute",
    )

    @tool(
        "job_list", description="List summaries of the background Bash jobs you can see in this session. Use next_cursor to get the next page.", args_schema=_BashJobListArgs,
        response_format="content_and_artifact", extras={"conversation_only": True, "strict": False, **read_governance,
            "result_contract": model_result_contract(BashJobPage, definition_ref="bash-job-page.v1")},
    )
    def job_list(config: RunnableConfig, limit: int = BASH_JOB_LIST_DEFAULT_LIMIT, cursor: int | None = None):
        result = service.list(scope=execution_scope(config), limit=limit, cursor=cursor)
        return "", tool_success(result.model_dump(mode="json"))

    @tool(
        "job_output", description="Read the status and published result of a background Bash job, including its exit status, truncation flags, and accessible output locations.", args_schema=_BashJobArgs,
        response_format="content_and_artifact", extras={"conversation_only": True, **read_governance,
            "result_contract": ToolResultContract(BashJobStatus, _render_job_output,
                                                  definition_ref="bash-job-output.v1")},
    )
    def job_output(job_id: str, config: RunnableConfig):
        result = service.output(DeferredWorkRef(kind="job", id=job_id), scope=execution_scope(config))
        return "", tool_success(result.model_dump(mode="json"))

    @tool(
        "job_kill", description="Request a stop for a background Bash job you are authorized to cancel. The stopping status confirms the request. Use the job receipt to check its final status.", args_schema=_BashJobArgs,
        response_format="content_and_artifact", extras={"conversation_only": True,
            "result_contract": model_result_contract(BashJobSummary, definition_ref="bash-job-kill.v1"),
            **governance_extras(business_effect="may_write", concurrency="exclusive", retry_safe=True, group="bash",
                                side_effects=("write_local",), permission_scope="bash:execute")},
    )
    def job_kill(job_id: str, config: RunnableConfig):
        result = service.kill(DeferredWorkRef(kind="job", id=job_id), scope=execution_scope(config))
        return "", tool_success(result.model_dump(mode="json", exclude={"receipt", "notice", "unavailable_outputs"}))

    return job_list, job_output, job_kill
