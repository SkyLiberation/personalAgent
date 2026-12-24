"""Bind process authorization and the confined Bash executor independently of tool visibility."""

from collections.abc import Iterator
from functools import partial

from personal_agent.application.bash_execution.lifecycle import BashLifecycle
from personal_agent.application.bash_execution.models import (
    BashExecutionAuthorization,
    BashExecutionLimits,
    BashExecutionProfile,
)
from personal_agent.application.workspace.sandbox import ProcessSandbox
from personal_agent.infra.bash_execution.backend import NativeBashExecutionBackend
from personal_agent.infra.workspace.deployment import WorkspaceDeployment
from personal_agent.infra.workspace.directories import LocalWorkspaceDirectories
from personal_agent.kernel.config import Settings
from personal_agent.kernel.prompt_registry import PromptCatalog
from personal_agent.orchestration.deferred_tool_access import DeferredToolAccess
from personal_agent.orchestration.plugin_api import Plugin
from personal_agent.plugins.core.session_data.journal import ReadonlySessionData
from personal_agent.plugins.execution.bash import InstalledBash, bash_service
from personal_agent.plugins.execution.experiment import Experiment
from personal_agent.plugins.sandbox.sandbox_policy.policy import SandboxPolicyService

from .access import BashSandbox


def bash_authorization(config: WorkspaceDeployment) -> BashExecutionAuthorization | None:
    return config.bash_authorization()


def bash_sandbox(policies: SandboxPolicyService, journal: ReadonlySessionData,
                 authorization: BashExecutionAuthorization | None) -> BashSandbox:
    return BashSandbox(policies, journal, authorization)


def bash_profile(settings: Settings, bash_authorization: BashExecutionAuthorization | None,
                 experiment: Experiment) -> BashExecutionProfile | None:
    if "bash" not in settings.active_plugins:
        return None
    if bash_authorization is not None:
        return bash_authorization.execution_profile()
    if (experiment_deployment := experiment.deployment) is not None:
        candidate_limits = experiment_deployment.limits
        return BashExecutionProfile(
            authorized_principal=experiment_deployment.authorized_principal,
            deployment_digest=experiment_deployment.deployment_digest,
            limits=BashExecutionLimits(
                timeout_seconds=candidate_limits.candidate_timeout_seconds,
                stdout_bytes=candidate_limits.stdout_bytes,
                stderr_bytes=candidate_limits.stderr_bytes,
            ),
        )
    return None


def bash_backend(settings: Settings, prompts: PromptCatalog, access: BashSandbox,
                 directories: LocalWorkspaceDirectories, sandbox: ProcessSandbox | None,
                 profile: BashExecutionProfile | None,
                 deferred_tools: DeferredToolAccess) -> Iterator[NativeBashExecutionBackend | None]:
    if profile is None:
        yield None
        return

    if sandbox is None:
        raise ValueError("Bash 缺少进程沙箱")
    bash_execution = NativeBashExecutionBackend(
        work_root=settings.data_dir / "bash_execution_jobs",
        profile=profile, access=access, sandbox=sandbox,
        directories=directories, prompts=prompts,
        foreground_cancellation=partial(deferred_tools.cancellation, "bash"),
    )
    try:
        yield bash_execution
    finally:
        bash_execution.close_persistent()


def lifecycle(bash: InstalledBash) -> BashLifecycle:
    return bash.lifecycle


PLUGIN = Plugin(host_services=(bash_authorization, bash_sandbox, bash_profile, bash_backend, bash_service, lifecycle))
