"""Use the same deployment and service for experiment calls and final delivery."""

from dataclasses import dataclass

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.experiment_records import ExperimentExecutionRecords
from personal_agent.application.conversation.research_delivery import ResearchExperimentCompletionUseCase
from personal_agent.application.conversation.tools.experiment import ExperimentPolicy
from personal_agent.application.retrieval_experiment.delivery import RetrievalExperimentCompletionService
from personal_agent.application.retrieval_experiment.models import RetrievalDeployment
from personal_agent.application.retrieval_experiment.service import RetrievalExperimentService
from personal_agent.infra.retrieval_experiment.backend import DockerExperimentBackend
from personal_agent.infra.retrieval_experiment.deployment import load_retrieval_deployment
from personal_agent.infra.storage.sqlite_conversation_journal import SqliteInteractionJournal
from personal_agent.kernel.config import Settings
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.tools import build_retrieval_experiment_tool

from .conversation_tools import PluginContribution, ToolGroup
from .workspace_sandbox import WorkspaceSandbox


@dataclass(frozen=True, slots=True)
class Experiment:
    deployment: RetrievalDeployment | None = None
    service: RetrievalExperimentService | None = None
    completion: ResearchExperimentCompletionUseCase | None = None


def experiment(
    settings: Settings,
    sandbox: WorkspaceSandbox,
    artifacts: ArtifactService,
    journal: SqliteInteractionJournal,
    prompts: PromptCatalog,
) -> Experiment:
    path = settings.retrieval_experiment_config_path
    if path is None:
        return Experiment()
    if sandbox.bash_authorization is not None:
        raise ValueError("Python通用分析许可与检索部署不能同时配置")
    deployment, environment = load_retrieval_deployment(path)
    service = RetrievalExperimentService(
        artifacts=artifacts,
        journal=ExperimentExecutionRecords(journal),
        execution=DockerExperimentBackend(deployment=deployment, environment=environment, prompts=prompts),
        deployment=deployment,
        prompts=prompts,
    )
    completion = RetrievalExperimentCompletionService(experiments=service, prompts=prompts)
    return Experiment(deployment, service, ResearchExperimentCompletionUseCase(
        experiments=completion, artifacts=artifacts, prompts=prompts,
    ))


def experiment_tools(experiment: Experiment, journal: SqliteInteractionJournal,
                     prompts: PromptCatalog) -> PluginContribution:
    if experiment.service is None:
        return PluginContribution()
    return PluginContribution((ToolGroup(
        (build_retrieval_experiment_tool(experiment.service, prompts=prompts),),
        durable=ExperimentPolicy(journal, prompts),
    ),))
