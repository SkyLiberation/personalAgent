"""The single accepted research experiment tool; no model-supplied identity."""

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, tool
from personal_agent.application.retrieval_experiment.models import (
    ExperimentAction,
    ExperimentToolArgs,
)
from personal_agent.application.retrieval_experiment.service import (
    RetrievalExperimentService,
)
from personal_agent.tools.base import (
    ToolArtifact,
    governance_extras,
    require_gateway_context,
    tool_response,
)

RETRIEVAL_EXPERIMENT_DESCRIPTION = """

## Purpose and results
Run development experiments, freeze exact results, or evaluate a frozen approach in the offline deployment authorized for this task. Combinations consume only actual result references; candidate consumes program_ref saved for this task and optional config_ref. Return the real status, a metric summary, and formal artifact references; failure or unknown status does not mean completion.

## Result references
receipt.result_refs and summaries.result_ref point to the business result experiment.json. Use these references for combination input_result_refs and freezing selected_result_ref. summary.publication is read-only content from that original business result; raw_result_ref, rankings_ref, metrics_ref, and similar fields point to subfiles from the same experiment. The existence of subfiles or a saved program does not represent another execution. Read the corresponding references when specific configuration or body content is needed.

## Program inputs
Candidate programs always start with python -I /inputs/program.py /inputs, where argv[1] is the read-only input directory. rankings_0.json, rankings_1.json, and so on are provided in input_result_refs order; each maps query_id → doc_id → finite numeric score. queries.json maps query_id → original query text, corpus_ids.json is an array of valid document IDs, and config.json is also present when config_ref is supplied. Only the Python standard library is available; network access and dependency installation are prohibited, and inputs contain no grading labels.

## Output and diagnostics
stdout must contain only ranking JSON of the same shape, covering all current queries, with at most this run's retrieve_k valid documents per query; empty rankings are allowed. Do not append metrics, logs, or completion claims. Write diagnostics to stderr. In failure receipts, diagnostic_refs point to actual execution facts and available bounded output; read them as needed and interpret them together with limitations. Logs do not represent valid rankings or scoring results."""


def build_retrieval_experiment_tool(
    service: RetrievalExperimentService,
) -> BaseTool:
    @tool(
        "retrieval_experiment",
        description=RETRIEVAL_EXPERIMENT_DESCRIPTION,
        args_schema=ExperimentToolArgs,
        response_format="content_and_artifact",
        extras=governance_extras(
            business_effect="write", concurrency="exclusive", retry_safe=False, group="retrieval_experiment",
            side_effects=("write_local",),
            permission_scope="experiment:execute",
            timeout_seconds=None,
            max_retries=0,
        ),
    )
    def retrieval_experiment(action: ExperimentAction, config: RunnableConfig):
        context = require_gateway_context(config)
        if context.accepted_request_digest is None:
            raise PermissionError('The experiment request has no accepted record.')
        result = service.execute(
            action,
            execution_scope=context.execution_scope,
            action_id=context.tool_call_id,
            request_digest=context.accepted_request_digest,
        )
        succeeded = result.receipt.status == "succeeded"
        return tool_response(
            ToolArtifact(
                ok=succeeded,
                data=result.model_dump(mode="json"),
                evidence=[],
                error=None
                if succeeded
                else 'Experiment status: {status}; {detail}'.format(status=result.receipt.status, detail=result.receipt.error_code or 'See the actual receipt.'),
                error_kind=None if succeeded else "unrecoverable",
            )
        )

    return retrieval_experiment
