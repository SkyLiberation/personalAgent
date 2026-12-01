"""Accept scoped tool requests and enforce their immutable request binding."""

from personal_agent.application.bash_execution.models import BashArgs, BashInputScope
from personal_agent.application.retrieval_experiment.models import ExperimentToolArgs
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.kernel.contracts.tool import ToolBindingIdentity
from personal_agent.kernel.contracts.tool_runtime import accepted_tool_request_digest

from .analysis_tasks import TaskHistorySource, task_traces
from .errors import ConversationOperationConflict
from .goal_maintenance import current_analysis_goal
from .goal_models import AnalysisGoalRef
from .model_history import selected_analysis_turns
from .models import (
    AcceptedArtifactToolRequest, AcceptedBashToolRequest, AcceptedExperimentToolRequest, AcceptedToolRequest,
    ActionGoalBinding, ActionGoalReview, InteractionTrace,
)
from .ports import ConversationRevisionStore
from .resource_projection import bash_workspace_files
from .tool_requests import WriteArtifactArgs


class ConversationToolAdmission:
    def __init__(self, journal: ConversationRevisionStore) -> None:
        self._journal = journal

    def record_action_goal_reviews(self, scope: ExecutionScope, reviews: tuple[ActionGoalReview, ...]) -> None:
        def record(latest):
            known = {item.binding.action_id for item in latest.action_goal_reviews}
            if known.intersection(item.binding.action_id for item in reviews):
                raise ConversationOperationConflict("action goal review already exists")
            return latest.model_copy(update={
                "revision": latest.revision + 1,
                "action_goal_reviews": (*latest.action_goal_reviews, *reviews),
            })
        self._journal.update(scope, record)

    def accept_tool_request(
        self,
        *,
        execution_scope: ExecutionScope,
        action_id: str,
        binding: ToolBindingIdentity,
        arguments: WriteArtifactArgs | ExperimentToolArgs | BashArgs,
        plan_step_id: str | None,
        action_goal_binding: ActionGoalBinding | None = None,
        goal_ref: AnalysisGoalRef | None = None,
        bash_input_scope: BashInputScope = "history",
    ) -> AcceptedToolRequest:
        if isinstance(arguments, WriteArtifactArgs):
            tool_name, request_type = "write_artifact", AcceptedArtifactToolRequest
        elif isinstance(arguments, ExperimentToolArgs):
            tool_name, request_type = "retrieval_experiment", AcceptedExperimentToolRequest
        elif isinstance(arguments, BashArgs):
            tool_name, request_type = "bash", AcceptedBashToolRequest
        else:
            raise TypeError("unsupported accepted tool request")
        request = request_type(
            action_id=action_id,
            binding=binding,
            execution_scope=execution_scope,
            arguments=arguments,
            request_digest=accepted_tool_request_digest(
                execution_scope=execution_scope,
                action_id=action_id,
                tool_name=tool_name,
                arguments=arguments,
            ),
            plan_step_id=plan_step_id,
            goal_ref=goal_ref,
        )
        if execution_scope.task_id != action_id or binding.operation_id != tool_name:
            raise PermissionError("accepted action identity does not match its scope")

        def accept(latest):
            check_tool_binding(latest, request, self._journal)
            review = next((item for item in latest.action_goal_reviews if item.binding.action_id == action_id), None)
            if review is not None or action_goal_binding is not None:
                if (review is None or review.binding != action_goal_binding
                        or review.binding.request_digest != request.request_digest
                        or review.judgment.verdict == "conflict"):
                    raise ConversationOperationConflict("tool acceptance differs from its action goal review")
            previous = next(
                (
                    item
                    for item in latest.accepted_tool_requests
                    if item.action_id == action_id
                ),
                None,
            )
            if previous is not None:
                if (
                    previous.execution_scope != request.execution_scope
                    or previous.tool_name != request.tool_name
                    or previous.arguments != request.arguments
                    or previous.request_digest != request.request_digest
                    or previous.binding != request.binding
                    or previous.plan_step_id != request.plan_step_id
                    or previous.goal_ref != request.goal_ref
                ):
                    raise ConversationOperationConflict(
                        "action_id is already bound to a different accepted request"
                    )
                return latest
            if tool_name in {"retrieval_experiment", "bash"} and (
                (latest.deployment_digest if tool_name == "retrieval_experiment"
                 else latest.bash_profile_digest) is None
                or latest.run_deadline_at is None
                or latest.max_execution_seconds is None
            ):
                raise PermissionError(
                    "当前运行没有绑定获准的执行配置、截止和额度"
                )
            accepted = request
            if isinstance(request, AcceptedBashToolRequest):
                workspace_files = bash_workspace_files(latest, self._journal, input_scope=bash_input_scope)
                if review is not None and tuple(file.resource_ref for file in workspace_files) != review.binding.input_refs:
                    raise ConversationOperationConflict("Bash workspace changed after action goal review")
                accepted = request.model_copy(update={"workspace_files": workspace_files})
            return latest.model_copy(
                update={
                    "revision": latest.revision + 1,
                    "accepted_tool_requests": (*latest.accepted_tool_requests, accepted),
                }
            )

        updated = self._journal.update(execution_scope, accept)
        return next(
            item
            for item in updated.accepted_tool_requests
            if item.action_id == action_id
        )


def check_tool_binding(
    trace: InteractionTrace, request: AcceptedToolRequest, history_source: TaskHistorySource,
) -> None:
    if request.goal_ref is not None:
        history = selected_analysis_turns(trace, task_traces(trace, history_source))
        current = current_analysis_goal(trace, history)
        if current is None or current.reference != request.goal_ref:
            raise ConversationOperationConflict("tool request is bound to an obsolete goal")
        if current.execution_control is not None and current.execution_control.mode != "running":
            raise ConversationOperationConflict("current execution control disallows tool writes")
    if request.plan_step_id is not None and not any(
        step.step_id == request.plan_step_id and step.status == "in_progress"
        for step in (trace.working_plan.steps if trace.working_plan is not None else ())
    ):
        raise ConversationOperationConflict("tool request is bound to an inactive plan step")


def accepted_tool_request(
    trace: InteractionTrace, scope: ExecutionScope, action_id: str, request_digest: str | None = None,
) -> AcceptedToolRequest:
    accepted = next(
        (
            item
            for item in trace.accepted_tool_requests
            if item.action_id == action_id
        ),
        None,
    )
    if (
        accepted is None
        or accepted.execution_scope != scope
        or scope.task_id != action_id
        or request_digest is not None
        and accepted.request_digest != request_digest
    ):
        raise PermissionError(
            "tool request has not been accepted in this exact scope"
        )
    expected = accepted_tool_request_digest(
        execution_scope=scope,
        action_id=action_id,
        tool_name=accepted.tool_name,
        arguments=accepted.arguments,
    )
    if expected != accepted.request_digest:
        raise PermissionError("accepted tool request digest is inconsistent")
    return accepted


def validate_accepted_tool_requests(previous: InteractionTrace, trace: InteractionTrace) -> None:
    for accepted in previous.accepted_tool_requests:
        current = next(
            (
                item
                for item in trace.accepted_tool_requests
                if item.action_id == accepted.action_id
            ),
            None,
        )
        if current is None or (
            current.execution_scope != accepted.execution_scope
            or current.tool_name != accepted.tool_name
            or current.arguments != accepted.arguments
            or current.request_digest != accepted.request_digest
            or current.binding != accepted.binding
            or current.plan_step_id != accepted.plan_step_id
            or current.goal_ref != accepted.goal_ref
        ):
            raise ConversationOperationConflict(
                "accepted tool request is immutable"
            )
