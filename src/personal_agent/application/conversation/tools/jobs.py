"""Keep the consumed version in the journal, out of the model-facing job result."""

from personal_agent.application.bash_execution.models import BashJobStatus

from personal_agent.plugins.core.tools.step import ToolPresentation, ToolStepHandler


def _present_job_output(_call, result: dict) -> ToolPresentation:
    if result.get("ok") is not True:
        return ToolPresentation(result)
    status = BashJobStatus.model_validate(result["data"])
    public_data = status.model_dump(mode="json", exclude={"notice"})
    return ToolPresentation({**result, "data": public_data}, consumed_notice=status.notice)


JOB_OUTPUT_HANDLER = ToolStepHandler(
    "job_output.v1", tool_names=frozenset({"job_output"}), present=_present_job_output,
)
