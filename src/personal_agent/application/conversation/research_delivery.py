"""Validate the submitted answer against actual experiment and Bash execution facts."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime, timedelta

from personal_agent.application.artifacts.models import ContentDigest
from personal_agent.application.bash_execution.models import BashInputManifest
from personal_agent.application.retrieval_experiment.delivery import (
    DeliveryGap, DeliveryIncomplete, RetrievalExperimentCompletionService,
)
from personal_agent.application.retrieval_experiment.models import RetrievalDeployment
from personal_agent.kernel.contracts.resource import ResourceRef
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, ExecutionScope
from personal_agent.kernel.contracts.prompt import PromptSpec

from .execution_profile import ExecutionLimits
from .records.experiment import experiment_records
from .models import (
    ActionObservation, DecisionFeedback, InteractionInput, InteractionTrace,
    SubmittedFinal,
)
from .ports import InteractionArtifactPort

RESEARCH_ENTRY_EXPLICIT_TEXT = PromptSpec('conversation.research_entry.explicit', 'v6-experiment-delivery-en.1', """

### Research delivery requirements
For this experiment, decide from actual results whether to gather more evidence, run experiments, or submit a complete report. When ready, submit the complete report. The runtime checks actual execution, freezing, configuration, and files; continue filling gaps after feedback, then prepare to submit again. Determine scope from the original user request and real results; do not force additional experiments or reading to demonstrate exploration.""")

EXPERIMENT_SUBMISSION_MISSING_TEXT = 'No complete report has been submitted, or feedback received after submission remains unresolved.'

SERVICE_EXPERIMENT_COMPLETION_REPAIR = (
    "Continue execution or complete this task's results according to the actual gaps. Existing "
    'experiments and drafts are preserved; rewriting the report alone cannot establish '
    'completion.'
)

EXPERIMENT_EXECUTION_UNSETTLED_TEXT = 'Bash analysis still has an unconfirmed execution and cannot be delivered as complete.'

EXPERIMENT_OUTPUT_ORIGINALS_MISSING_TEXT = 'The original Bash analysis outputs cannot be restored, so the result cannot be delivered as complete.'


def pending_experiment_submission(inputs: Sequence[InteractionInput]) -> SubmittedFinal | None:
    """A new observation or repair feedback returns control to the model."""
    for item in reversed(inputs):
        if isinstance(item, SubmittedFinal):
            return item if item.final.disposition == "answer" else None
        if isinstance(item, (ActionObservation, DecisionFeedback)):
            return None
    return None


def experiment_submission(
    trace: InteractionTrace
) -> SubmittedFinal:
    submission = pending_experiment_submission(trace.inputs)
    if submission is None or not submission.final.message.strip():
        raise DeliveryIncomplete(DeliveryGap(code="fact_missing", message=EXPERIMENT_SUBMISSION_MISSING_TEXT))
    ref = submission.resource_ref
    if (ref.owner != trace.principal or ref.resource_type != "conversation_final"
            or ref.resource_id != f"{trace.turn_id}:final"):
        raise DeliveryIncomplete(DeliveryGap(code="identity_mismatch", message='The submitted report does not belong to the current task and principal.'))
    return submission


class ExperimentDeployment:
    def __init__(self, *, deployment: RetrievalDeployment, experiments: RetrievalExperimentCompletionService,
                 artifacts: InteractionArtifactPort) -> None:
        self.deployment = deployment
        self.experiments = experiments
        self.artifacts = artifacts

    @property
    def digest(self) -> ContentDigest:
        return self.deployment.deployment_digest

    @property
    def instruction(self) -> PromptSpec:
        return RESEARCH_ENTRY_EXPLICIT_TEXT

    def bind(self, principal: AuthenticatedPrincipal, attachments: tuple[ResourceRef, ...],
             now: datetime) -> ExecutionLimits | None:
        if self.deployment.authorized_principal != principal or any(
            item.resource_ref not in attachments for item in self.deployment.materials if item.role != "test_qrels"
        ):
            return None
        limits = self.deployment.limits
        return ExecutionLimits(now + timedelta(seconds=limits.run_timeout_seconds),
                               limits.max_execution_seconds, deployment_digest=self.digest)

    def verify(self, trace: InteractionTrace, *, restoring: bool) -> DecisionFeedback | None:
        try:
            self.validate(trace)
        except DeliveryIncomplete as error:
            if restoring:
                raise
            return DecisionFeedback(
                action_id="experiment-delivery", reason_code="experiment_delivery_incomplete",
                message=json.dumps([gap.model_dump(mode="json") for gap in error.gaps], ensure_ascii=False),
                required_repair=SERVICE_EXPERIMENT_COMPLETION_REPAIR,
            )
        return None

    @staticmethod
    def scope(trace: InteractionTrace) -> ExecutionScope:
        return ExecutionScope(principal=trace.principal, turn_id=trace.turn_id,
                              session_id=trace.session_id, task_id="research_delivery")

    def validate(self, trace: InteractionTrace) -> None:
        submission = experiment_submission(trace)
        if trace.final_message is not None and trace.final_message != submission.final:
            raise DeliveryIncomplete(DeliveryGap(code="identity_mismatch", message='The final answer is not the current report submission.'))
        self._validate_bash_results(trace)
        self.experiments.validate(execution_scope=self.scope(trace), records=experiment_records(trace.accepted_tool_requests))

    def _validate_bash_results(self, trace: InteractionTrace) -> None:
        """核对原 Journal 的实际执行、输入身份与终态，不创建文件交付集合。"""
        for request in trace.accepted_tool_requests:
            if request.tool_name != "bash":
                continue
            scope = request.execution_scope
            if (
                scope.principal != trace.principal
                or scope.turn_id != trace.turn_id
                or scope.session_id != trace.session_id
            ):
                raise PermissionError("Bash接受请求不属于当前run及主体")
            command, execution, receipt = request.command, request.execution, request.receipt
            if command is None:
                if execution is not None or receipt is not None:
                    raise ValueError("Bash实际执行缺少原冻结Command")
                continue
            if (
                command.execution_scope != scope
                or command.action_id != request.action_id
                or command.request_digest != request.request_digest
                or command.deployment_digest != trace.deployment_digest
            ):
                raise PermissionError("Bash实际Command与原接受身份不同")
            if (
                execution is None
                or execution.status in {"dispatching", "unknown"}
                or receipt is None
                or receipt.status == "unknown"
            ):
                raise DeliveryIncomplete(DeliveryGap(
                    code="execution_unsettled", message=EXPERIMENT_EXECUTION_UNSETTLED_TEXT,
                ))
            if (
                receipt.action_id != command.action_id
                or receipt.command_digest != command.command_digest
                or receipt.program_ref != command.program.resource_ref
                or receipt.limits != command.limits
                or receipt.process_exit_code != execution.process_exit_code
                or receipt.elapsed_seconds != execution.elapsed_seconds
            ):
                raise ValueError("Bash回执与冻结Command或实际进程事实不同")
            if (
                not execution.output_available
                or receipt.stdout_ref is None
                or receipt.stderr_ref is None
            ):
                raise DeliveryIncomplete(DeliveryGap(
                    code="artifact_missing", message=EXPERIMENT_OUTPUT_ORIGINALS_MISSING_TEXT,
                ))
            if (
                receipt.status != execution.status
                and not (execution.status == "succeeded" and receipt.status == "invalid_output")
            ):
                raise ValueError("Bash回执状态与实际进程终态不同")
            manifest = BashInputManifest(
                command_digest=command.command_digest, program=command.program,
                inputs=command.inputs, limits=command.limits,
            )
            try:
                for identity in (command.program, *command.inputs):
                    item = self.artifacts.resource_item(
                        identity.resource_ref, principal=trace.principal, owner=trace.principal,
                    )
                    if (
                        item.resource_ref != identity.resource_ref
                        or item.content_digest != identity.content_digest
                        or item.size_bytes != identity.size_bytes
                    ):
                        raise ValueError("Bash分析输入与实际冻结原件不同")
                snapshot = self.artifacts.read_snapshot(
                    receipt.input_manifest_ref, principal=trace.principal, owner=trace.principal,
                )
                for ref in (receipt.stdout_ref, receipt.stderr_ref):
                    self.artifacts.resource_item(ref, principal=trace.principal, owner=trace.principal)
            except FileNotFoundError as error:
                raise DeliveryIncomplete(DeliveryGap(
                    code="artifact_missing", message='An original Bash program, input, or execution manifest is missing.',
                )) from error
            if BashInputManifest.model_validate_json(snapshot.content) != manifest:
                raise ValueError("Bash输入清单与实际冻结Command不同")
