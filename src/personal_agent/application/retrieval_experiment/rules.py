"""检索实验冻结与最终执行的唯一无 IO 规则。"""

from __future__ import annotations


from .contracts import (
    Coverage,
    DatasetManifest,
    ExperimentResult,
    FrozenExperiment,
    InputRecipe,
)

EXPERIMENT_RULES_COVERAGE_TEXT = 'The frozen result is missing complete, consistent development query execution facts.'

EXPERIMENT_RULES_BASELINE_INPUTS_TEXT = 'This version freezes only trusted baseline inputs from the same development dataset.'


def recipe(result: ExperimentResult) -> InputRecipe:
    return InputRecipe(
        config=result.config, implementation=result.implementation, model=result.model
    )


def freeze_experiment(
    result: ExperimentResult,
    result_digest: str,
    coverage: Coverage,
    parents: tuple[ExperimentResult, ...],
    parent_digests: tuple[str, ...],
    *,
    program_digest: str | None = None,
    config_digest: str | None = None,
) -> FrozenExperiment:
    if result.dataset.split != "train":
        raise ValueError('A plan can be frozen only from development results.')
    query_ids = tuple(item.query_id for item in coverage.queries)
    if (
        not query_ids
        or len(query_ids) != len(set(query_ids))
        or len(query_ids) != result.metrics.query_count
        or coverage.dataset_id != result.dataset.dataset_id
        or coverage.split_id != result.dataset.split_id
        or coverage.split != "train"
    ):
        raise ValueError(EXPERIMENT_RULES_COVERAGE_TEXT)
    if parent_digests != result.input_results or len(parents) != len(parent_digests):
        raise ValueError('The input rankings supplied for freezing differ from the actual execution.')
    for parent in parents:
        if parent.dataset != result.dataset or parent.config.method not in {
            "bm25",
            "dense",
        }:
            raise ValueError(EXPERIMENT_RULES_BASELINE_INPUTS_TEXT)
    if result.candidate and (
        program_digest != result.candidate.source_sha256
        or config_digest != result.candidate.config_sha256
    ):
        raise ValueError('The candidate source code or configuration differs from the executed version.')
    return FrozenExperiment(
        dataset_id=result.dataset.dataset_id,
        development_split_id=result.dataset.split_id,
        development_result_sha256=result_digest,
        development_query_ids=query_ids,
        recipe=recipe(result),
        inputs=tuple(recipe(parent) for parent in parents),
        program_sha256=program_digest if result.candidate else None,
        program_config_sha256=config_digest if result.candidate else None,
        candidate_image_id=result.candidate.image_id if result.candidate else None,
        candidate_timeout_seconds=(
            result.candidate.timeout_seconds if result.candidate else None
        ),
    )


def validate_final_dataset(frozen: FrozenExperiment, manifest: DatasetManifest) -> None:
    if manifest.split != "test" or manifest.dataset_id != frozen.dataset_id:
        raise ValueError('The test data differs from the frozen dataset snapshot.')
    if set(manifest.query_ids) & set(frozen.development_query_ids):
        raise ValueError('The test queries overlap with development queries.')


def validate_final_result(frozen: FrozenExperiment, actual: ExperimentResult) -> None:
    if recipe(actual) != frozen.recipe:
        raise ValueError('The actual test implementation or model differs from the frozen version.')
    if frozen.program_sha256 is not None and (
        actual.candidate is None
        or actual.candidate.image_id != frozen.candidate_image_id
        or actual.candidate.source_sha256 != frozen.program_sha256
        or actual.candidate.config_sha256 != frozen.program_config_sha256
        or actual.candidate.timeout_seconds != frozen.candidate_timeout_seconds
    ):
        raise ValueError('The actual test candidate identity differs from the frozen plan.')
