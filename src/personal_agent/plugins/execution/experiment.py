"""Use the same deployment and service for experiment calls and final delivery."""

from dataclasses import dataclass

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.conversation.contributions import ParentServices
from personal_agent.application.conversation.experiment_records import (
    ExperimentExecutionRecords,
)
from personal_agent.application.conversation.ports import ConversationRevisionStore
from personal_agent.application.conversation.research_delivery import (
    ExperimentDeployment,
)
from personal_agent.application.conversation.tools.experiment import ExperimentPolicy
from personal_agent.application.retrieval_experiment.delivery import (
    RetrievalExperimentCompletionService,
)
from personal_agent.application.retrieval_experiment.models import RetrievalDeployment
from personal_agent.application.retrieval_experiment.service import (
    RetrievalExperimentService,
)
from personal_agent.infra.retrieval_experiment.backend import DockerExperimentBackend
from personal_agent.infra.retrieval_experiment.deployment import (
    load_retrieval_deployment,
)
from personal_agent.kernel.config import Settings
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.plugin_api import PluginContribution, ToolGroup
from personal_agent.application.bash_execution.models import BashExecutionAuthorization
from personal_agent.tools import build_retrieval_experiment_tool


@dataclass(frozen=True, slots=True)
class Experiment:
    service: RetrievalExperimentService | None = None
    profile: ExperimentDeployment | None = None

    @property
    def deployment(self) -> RetrievalDeployment | None:
        return self.profile.deployment if self.profile is not None else None


def experiment(
    settings: Settings,
    bash_authorization: BashExecutionAuthorization | None,
    artifacts: ArtifactService,
    journal: ConversationRevisionStore,
    prompts: PromptCatalog,
) -> Experiment:
    path = settings.retrieval_experiment_config_path
    if path is None or "experiment" not in settings.root_plugins:
        return Experiment()
    if bash_authorization is not None:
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
    return Experiment(service, ExperimentDeployment(
        deployment=deployment, experiments=completion, artifacts=artifacts, prompts=prompts,
    ))


def experiment_tools(experiment: Experiment, journal: ConversationRevisionStore,
                     prompts: PromptCatalog) -> PluginContribution:
    if experiment.service is None:
        return PluginContribution()
    if experiment.profile is None:
        raise ValueError("实验工具必须绑定部署和交付检查")
    return PluginContribution((ToolGroup(
        (build_retrieval_experiment_tool(experiment.service, prompts=prompts),),
        durable=ExperimentPolicy(journal, prompts),
    ),), parent=ParentServices(deployment=experiment.profile))
