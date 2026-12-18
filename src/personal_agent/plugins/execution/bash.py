"""Bind Bash execution, its session-facing behavior and optional job tools together."""

import logging
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from functools import partial

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.bash_execution.background import BashBackgroundJobs
from personal_agent.application.bash_execution.lifecycle import BashLifecycle
from personal_agent.application.bash_execution.models import (
    BASH_DEFAULT_INPUTS_DIR,
    BASH_SHARED_INPUTS_DIR,
    BashExecutionLimits,
    BashExecutionProfile,
)
from personal_agent.application.bash_execution.service import BashExecutionService
from personal_agent.application.conversation.bash_authorization import (
    delegated_bash_allowed,
)
from personal_agent.application.conversation.bash_records import BashExecutionRecords
from personal_agent.application.conversation.contributions import ParentServices
from personal_agent.application.conversation.deferred_authorization import (
    DeferredWorkAuthorization,
)
from personal_agent.application.conversation.deferred_runtime import (
    DeferredConversation,
)
from personal_agent.application.conversation.tools.bash import (
    BashPolicy,
    bash_step_handler,
)
from personal_agent.application.conversation.tools.jobs import JOB_OUTPUT_HANDLER
from personal_agent.infra.bash_execution.backend import NativeBashExecutionBackend
from personal_agent.infra.bash_execution.jobs import SqliteBashBackgroundJobs
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.deferred_tool_access import DeferredToolAccess
from personal_agent.orchestration.plugin_api import PluginContribution, ToolGroup
from personal_agent.orchestration.workspace_sandbox import WorkspaceSandbox
from personal_agent.plugins.core.session_data.journal import SessionData
from personal_agent.tools.bash import build_bash_tool
from personal_agent.tools.jobs import build_job_tools

from .experiment import Experiment

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class InstalledBash:
    lifecycle: BashLifecycle
    background: BashBackgroundJobs | None = None
    script_input_root: str | None = None
    service: BashExecutionService | None = None
    store: SqliteBashBackgroundJobs | None = None

    def submission(self, binding: AgentPreset) -> BashBackgroundJobs | None:
        if "tool-jobs" not in binding.plugins:
            return None
        if not all(binding.tools.allows(name, "bash") for name in ("bash", "job_output", "job_kill")):
            return None
        return self.background


def bash_backend(settings: Settings, prompts: PromptCatalog, sandbox: WorkspaceSandbox,
                 deferred_tools: DeferredToolAccess, experiment: Experiment) -> Iterator[NativeBashExecutionBackend | None]:
    if "bash" not in settings.active_plugins:
        yield None
        return
    experiment_deployment = experiment.deployment
    bash_authorization = sandbox.bash_authorization
    sandbox_policies = sandbox.policies
    if bash_authorization is not None:
        bash_profile = bash_authorization.execution_profile()
    elif experiment_deployment is not None:
        candidate_limits = experiment_deployment.limits
        bash_profile = BashExecutionProfile(
            authorized_principal=experiment_deployment.authorized_principal,
            deployment_digest=experiment_deployment.deployment_digest,
            limits=BashExecutionLimits(
                timeout_seconds=candidate_limits.candidate_timeout_seconds,
                stdout_bytes=candidate_limits.stdout_bytes,
                stderr_bytes=candidate_limits.stderr_bytes,
            ),
        )
    else:
        yield None
        return

    bash_execution = NativeBashExecutionBackend(
        work_root=settings.data_dir / "bash_execution_jobs",
        profile=bash_profile, policies=sandbox_policies,
        directories=sandbox.directories, prompts=prompts,
        foreground_cancellation=partial(deferred_tools.cancellation, "bash"),
    )
    try:
        yield bash_execution
    finally:
        bash_execution.close_persistent()


def bash_service(bash_execution: NativeBashExecutionBackend | None, settings: Settings, prompts: PromptCatalog,
                 artifacts: ArtifactService, conversation_journal: SessionData,
                 sandbox: WorkspaceSandbox, deferred: DeferredConversation, deferred_tools: DeferredToolAccess,
                 deferred_authorization: DeferredWorkAuthorization, workers: ExitStack) -> InstalledBash:
    if bash_execution is None:
        return InstalledBash(BashLifecycle())
    bash_profile = bash_execution.profile
    bash_authorization = sandbox.bash_authorization
    if not bash_execution.available:
        logger.warning("Native Bash sandbox runner unavailable")
    bash_jobs = None
    if bash_profile.allow_background and "tool-jobs" in settings.root_plugins:
        bash_jobs = SqliteBashBackgroundJobs(settings.data_dir / "bash_jobs.sqlite3")
    service = BashExecutionService(
        artifacts=artifacts, journal=BashExecutionRecords(conversation_journal, jobs=bash_jobs,
            authorization=bash_authorization), execution=bash_execution,
        profile=bash_profile, prompts=prompts,
    )
    jobs = None
    if bash_jobs is not None:
        jobs = BashBackgroundJobs(
            jobs=bash_jobs, execution=bash_execution, profile=bash_profile, artifacts=artifacts,
            load=service.load_background_command, publish=service.publish_outcome,
            locate_input=service.locate_input, prompts=prompts, clock=service.clock,
            parent_for=deferred.parent_for, enqueue=deferred.journal.enqueue, reserve=deferred.reserve,
            deadline_for=deferred.deadline_for,
            is_parent_closed=deferred_authorization.bash_parent_closed, authorize=deferred_authorization.authorize_job,
            max_workers=settings.deferred_work.max_job_workers,
        )
        workers.callback(jobs.stop)
    script_input_root = None
    if bash_execution.available and "bash" in settings.root_plugins and settings.conversation_tools.allows_bash:
        script_input_root = BASH_SHARED_INPUTS_DIR if bash_profile.workspace is not None else BASH_DEFAULT_INPUTS_DIR
    return InstalledBash(BashLifecycle(bash_execution, bash_jobs), jobs, script_input_root, service, bash_jobs)


def bash_tools(bash: InstalledBash, binding: AgentPreset, prompts: PromptCatalog, sandbox: WorkspaceSandbox,
               journal: SessionData, deferred_tools: DeferredToolAccess,
               backend: NativeBashExecutionBackend | None) -> PluginContribution:
    if bash.service is None or backend is None:
        return PluginContribution()
    authorization = sandbox.bash_authorization
    jobs = bash.submission(binding)
    tool = build_bash_tool(bash.service, prompts=prompts, jobs=jobs)
    return PluginContribution(tools=(ToolGroup(
        (tool.tool,), step=bash_step_handler(sandbox.policies, prompts, tool.model_arguments),
        durable=BashPolicy(journal, prompts, backend.profile, authorization,
                           bash.store if jobs is not None else None, sandbox.policies, available=backend.available),
        child_grant=(partial(delegated_bash_allowed, authorization=authorization, journal=journal)
                     if deferred_tools.uses_unscoped_tools and authorization is not None else None),
    ),))


def job_tools(bash: InstalledBash, prompts: PromptCatalog, deferred: DeferredConversation) -> PluginContribution:
    if bash.background is None:
        return PluginContribution()
    listing, output, kill = build_job_tools(bash.background, prompts=prompts)
    return PluginContribution(
        tools=(ToolGroup((listing, output), step=JOB_OUTPUT_HANDLER, result_reader=True), ToolGroup((kill,))),
        parent=ParentServices(deferred=deferred),
    )
