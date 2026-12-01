"""English mirrors of conversation runtime feedback and terminal explanations."""

from personal_agent.kernel.prompt_registry import PromptTranslation


TRANSLATIONS = {
    'conversation.service.experiment_restore_validation_unavailable': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='Experiment completion validation is unavailable; the completed answer cannot be restored.',
    ),
    'conversation.service.experiment_delivery_restore_unavailable': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='The experiment delivery service is unavailable; the report submission cannot be restored.',
    ),
    'conversation.service.run_deadline_limitation': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template="This task's runtime limit has been reached. Committed artifacts are preserved; unfinished work does not count as complete delivery.",
    ),
    'conversation.service.experiment_delivery_check_unavailable': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='The experiment delivery service is unavailable; the report submission cannot be checked.',
    ),
    'conversation.service.plan_review_ready': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='The plan is ready. Work will continue after you adjust or confirm it.',
    ),
    'conversation.service.experiment_completion_repair': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template="Continue execution or complete this task's results according to the actual gaps. Existing experiments and drafts are preserved; rewriting the report alone cannot establish completion.",
    ),
    'conversation.service.experiment_validation_unavailable': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='Experiment completion validation is unavailable; the answer cannot be completed.',
    ),
    'conversation.service.experiment_incomplete_prefix': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='Experiment delivery is still incomplete: ',
    ),
    'conversation.service.artifact_unavailable': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='The committed original is currently unavailable: {resource}. It was not re-executed or replaced.',
    ),
    'conversation.service.artifact_unavailable_repair': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='Continue using the originals that remain available, or state the missing material honestly. The original may be read again after it is restored; do not guess its contents.',
    ),
    'conversation.service.background_unavailable': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='Background tasks that continue after this response ends, or can be queried or adjusted later, are not currently supported. No background work was started. You can continue the work in the current conversation.',
    ),
    'conversation.service.verification_budget_exhausted': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='The tool-call budget is exhausted; no new verification has started.',
    ),
    'conversation.service.answer_result_repair': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='Submit complete visible body text or a valid native operation according to the current answer module. This body text was not accepted.',
    ),
    'conversation.service.final_operation_repair': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='Correct the operation using its current Schema and an allowed base-draft ID. This complete operation was not applied.',
    ),
    'conversation.service.model_deadline_exceeded': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template="This task's runtime limit has been reached; no new work can start. Committed results are preserved.",
    ),
    'conversation.service.model_budget_exhausted': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template="Known model usage has reached this task's allowance; no new work can start. Committed results are preserved.",
    ),
    'conversation.service.unsettled_execution': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='This analysis task still has unsettled tool executions; restore their execution state first.',
    ),
    'conversation.service.model_capacity_missing': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='The execution configuration lacks a capacity profile matching the current model. This model call has not started.',
    ),
    'conversation.service.history_summary_incomplete': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='The history summary did not complete. Original records and incurred usage are preserved.',
    ),
    'conversation.service.history_summary_inactive': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='The history summary was not activated: {failure}',
    ),
    'conversation.service.model_journal_incomplete': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='Model-call recording or recovery did not complete. Saved originals and actual usage are preserved.',
    ),
    'conversation.service.model_request_failed': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='The model request did not obtain a usable response.',
    ),
    'conversation.service.model_output_invalid': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='The model output does not satisfy the current interaction contract.',
    ),
    'conversation.service.model_response_record_incomplete': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='The model response was not fully recorded. Saved originals and actual usage are preserved.',
    ),
    'conversation.service.model_capacity_refused': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template="The current model request exceeds its declared capacity boundary, or the deployment's capacity information does not match the actual request. This call was stopped.",
    ),
    'conversation.service.artifact_refetch': PromptTranslation(
        source_version='v2', version='en.v2',
        template='Duplicate tool call. Execution skipped.',
    ),
    'conversation.service.artifact_repair_read': PromptTranslation(
        source_version='v2-file-path', version='en.v2-file-path',
        template='Use `{tool}` with `file_path` set to `{file_path}` and choose a relevant `start_line`.',
    ),
    'conversation.service.artifact_repair_search': PromptTranslation(
        source_version='v2-file-path', version='en.v2-file-path',
        template='Use `{tool}` with `file_path` set to `{file_path}` and a `keyword` to locate relevant content.',
    ),
    'conversation.service.artifact_repair_unavailable': PromptTranslation(
        source_version='v2-file-path', version='en.v2-file-path',
        template='No declared read or search action accepts original `{file_path}` in this request.',
    ),
    'conversation.service.duplicate_call_id': PromptTranslation(
        source_version='v1', version='en.v1',
        template='Call identity `{call_id}` is bound to an earlier committed operation. The duplicate did not execute.',
    ),
    'conversation.service.duplicate_call_repair': PromptTranslation(
        source_version='v1', version='en.v1',
        template='Use the committed result first. If a new operation is necessary, issue a new valid call. The native tool protocol binds its identity.',
    ),
    'conversation.context.tool.outcome_unknown': PromptTranslation(
        source_version='v1', version='en.v1',
        template='Recovery found no recorded result for {tool_name}. The write may already have taken effect. Check the target system with a read-only tool before trying the write again. If the outcome cannot be verified, tell the user it is unknown.',
    ),
    'conversation.service.operation_repair': PromptTranslation(
        source_version='v1', version='en.v1',
        template="Explain why the operation did not start. Clarify missing business input with the user while preserving the original goal.",
    ),
    'conversation.service.execution_permission_missing': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='This task has no bound execution permission for that tool.',
    ),
    'conversation.service.execution_permission_repair': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='Use capabilities available to this task, or explain that an authorized execution environment is missing.',
    ),
    'conversation.service.resource_reference_not_allowed': PromptTranslation(
        source_version='2026-10-27.v2-file-path',
        version="2026-10-27.en.v2-file-path",
        template="Only exact file paths supplied by this task's inputs or committed receipts may be read.",
    ),
    'conversation.service.resource_reference_repair': PromptTranslation(
        source_version='2026-10-27.v2-file-path',
        version="2026-10-27.en.v2-file-path",
        template='Use a file_path supplied by current inputs or committed receipts.',
    ),
    'conversation.service.experiment_mutation_deadline': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='The experiment runtime limit has been reached; no new mutation call can be dispatched.',
    ),
    'conversation.service.execution_budget_limitation': PromptTranslation(
        source_version='2026-10-27.v1',
        version="2026-10-27.en.v1",
        template='This interaction has reached its execution budget; no substitute answer was generated. Increase the budget to continue from committed results.',
    ),
}
