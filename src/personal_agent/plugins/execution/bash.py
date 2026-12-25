"""Bind Bash execution, its session-facing behavior and optional job tools together."""

import logging
from contextlib import ExitStack
from dataclasses import dataclass
from functools import partial

from personal_agent.application.artifacts import ArtifactService
from personal_agent.application.bash_execution.background import BashBackgroundJobs
from personal_agent.application.bash_execution.lifecycle import BashLifecycle
from personal_agent.application.bash_execution.models import (
    BashExecutionAuthorization,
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
from personal_agent.application.workspace.sandbox import (
    INPUTS_ROOT,
    SCRATCH_ROOT,
    SHARED_INPUTS_ROOT,
)
from personal_agent.infra.bash_execution.backend import NativeBashExecutionBackend
from personal_agent.infra.bash_execution.jobs import SqliteBashBackgroundJobs
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.tool import AgentPreset
from personal_agent.kernel.contracts.prompt import PromptSpec
from personal_agent.orchestration.deferred_tool_access import DeferredToolAccess
from personal_agent.orchestration.plugin_api import PluginContribution, ToolGroup
from personal_agent.plugins.core.session_data.journal import SessionData
from personal_agent.plugins.core.system_prompt.sections import PromptProvider, PromptSection
from personal_agent.plugins.sandbox.bash_sandbox.access import BashSandbox
from personal_agent.tools.bash import build_bash_tool
from personal_agent.tools.jobs import build_job_tools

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


def bash_service(bash_execution: NativeBashExecutionBackend | None, settings: Settings, artifacts: ArtifactService, conversation_journal: SessionData,
                 bash_authorization: BashExecutionAuthorization | None, deferred: DeferredConversation, deferred_tools: DeferredToolAccess,
                 deferred_authorization: DeferredWorkAuthorization, workers: ExitStack) -> InstalledBash:
    if bash_execution is None:
        return InstalledBash(BashLifecycle())
    bash_profile = bash_execution.profile
    if not bash_execution.available:
        logger.warning("Native Bash sandbox runner unavailable")
    bash_jobs = None
    if bash_profile.allow_background and "tool-jobs" in settings.root_plugins:
        bash_jobs = SqliteBashBackgroundJobs(settings.data_dir / "bash_jobs.sqlite3")
    service = BashExecutionService(
        artifacts=artifacts, journal=BashExecutionRecords(conversation_journal, jobs=bash_jobs,
            authorization=bash_authorization), execution=bash_execution,
        profile=bash_profile,
    )
    jobs = None
    if bash_jobs is not None:
        jobs = BashBackgroundJobs(
            jobs=bash_jobs, execution=bash_execution, profile=bash_profile, artifacts=artifacts,
            load=service.load_background_command, publish=service.publish_outcome,
            locate_input=service.locate_input, clock=service.clock,
            parent_for=deferred.parent_for, enqueue=deferred.journal.enqueue, reserve=deferred.reserve,
            deadline_for=deferred.deadline_for,
            is_parent_closed=deferred_authorization.bash_parent_closed, authorize=deferred_authorization.authorize_job,
            max_workers=settings.deferred_work.max_job_workers,
        )
        workers.callback(jobs.stop)
    script_input_root = None
    if bash_execution.available and "bash" in settings.root_plugins and settings.conversation_tools.allows_bash:
        script_input_root = SHARED_INPUTS_ROOT if bash_profile.workspace is not None else INPUTS_ROOT
    return InstalledBash(BashLifecycle(bash_execution, bash_jobs), jobs, script_input_root, service, bash_jobs)


BASH_GUIDANCE = PromptSection(
    PromptSpec("bash.results", "v1", (
        "Check the status and any exit code when a command finishes. Investigate failures before relying "
        "on the result. Never bypass a sandbox or approval denial through a different tool."
    )),
    when=lambda ctx: "bash" in ctx.actions,
)


def _bash_description(profile: BashExecutionProfile, *, background: bool) -> str:
    parts = ["Use Bash to run programs, tests and pipelines or discover paths in the Linux sandbox."]
    if profile.workspace is not None:
        parts.append(
            f"Working directory: {profile.workspace.root}. Read task files under {SHARED_INPUTS_ROOT}/ "
            "using the relative file_path from the receipt. Attachments are in its attachments/ directory."
        )
    else:
        parts.append(
            "Start in read-only /workspace. Resolve task file paths from receipts there. "
            "User attachments are in attachments/."
        )
    if profile.persistent_bash and profile.workspace is None:
        parts.append(
            "The working directory, shell state and background processes persist across commands and turns. "
            "Timeout, sandbox mode change or shell exit ends the shell and its background processes."
        )
    else:
        parts.append("Each command starts a fresh shell.")
    if profile.workspace is None and (profile.task_workspace or profile.persistent_bash):
        parts.append(f"Files in {SCRATCH_ROOT} persist within this authorized task.")
    else:
        parts.append("/tmp is isolated between calls.")
    if background:
        parts.append(
            "With user permission, run_in_background returns a job handle. Acceptance does not mean completion. "
            "Wait for the final receipt or check the job with the available job tools."
        )
    return " ".join(parts)


def bash_tools(bash: InstalledBash, binding: AgentPreset, access: BashSandbox,
               authorization: BashExecutionAuthorization | None,
               journal: SessionData, deferred_tools: DeferredToolAccess,
               backend: NativeBashExecutionBackend | None) -> PluginContribution:
    if bash.service is None or backend is None:
        return PluginContribution()
    jobs = bash.submission(binding)
    description = _bash_description(bash.service.profile, background=jobs is not None)
    tool = build_bash_tool(bash.service, description=description, jobs=jobs)
    return PluginContribution(tools=(ToolGroup(
        (tool.tool,), step=bash_step_handler(access, tool.model_arguments),
        durable=BashPolicy(journal, backend.profile, authorization,
                           bash.store if jobs is not None else None, access, available=backend.available),
        child_grant=(partial(delegated_bash_allowed, authorization=authorization, journal=journal)
                     if deferred_tools.uses_unscoped_tools and authorization is not None else None),
    ),), prompt_providers=(PromptProvider((BASH_GUIDANCE,)),))


def job_tools(bash: InstalledBash, deferred: DeferredConversation) -> PluginContribution:
    if bash.background is None:
        return PluginContribution()
    listing, output, kill = build_job_tools(bash.background)
    return PluginContribution(
        tools=(ToolGroup((listing, output), step=JOB_OUTPUT_HANDLER, result_reader=True), ToolGroup((kill,))),
        parent=ParentServices(deferred=deferred),
    )
