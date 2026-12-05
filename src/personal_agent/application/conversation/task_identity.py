"""Task identity and the committed ownership of background result turns."""

from personal_agent.kernel.contracts.background import ParentTaskBinding

from .deferred_results import parent_task
from .models import ActionObservation, InteractionTrace


def is_task_origin(trace: InteractionTrace) -> bool:
    return (trace.source_platform == "web" and not trace.session_id.startswith("child_")
            and trace.goal_round is None and trace.job_result is None and trace.messages[-1].role == "user")


def task_binding(trace: InteractionTrace) -> ParentTaskBinding | None:
    if is_task_origin(trace):
        return parent_task(trace)
    if trace.job_result is not None:
        return trace.job_result.origin
    origin = trace.goal_job_origin
    if origin is not None and any(
        isinstance(item, ActionObservation)
        and any(notice is not None and notice.parent == origin and notice.work.kind == "job"
                for notice in (item.deferred_notice, item.job_output_notice))
        for item in trace.inputs
    ):
        return origin
    return None
