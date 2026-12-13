"""Retire Bash work under the caller's workspace fence."""

from dataclasses import dataclass

from personal_agent.application.workspace.sandbox import SandboxBusy
from personal_agent.kernel.contracts.scope import (
    AuthenticatedPrincipal,
    ExecutionScope,
    SessionId,
)

from .ports import BashBackgroundJobPort, BashSessionPort


@dataclass(frozen=True, slots=True)
class BashLifecycle:
    backend: BashSessionPort | None = None
    jobs: BashBackgroundJobPort | None = None

    def retire_session(self, principal: AuthenticatedPrincipal, session_id: SessionId) -> None:
        jobs = self.jobs
        if jobs is not None and any(
            job.source.parent.principal == principal and job.source.parent.session_id == session_id
            and job.dispatched and (job.receipt is None or job.status == "unknown")
            for job in jobs.execution_candidates()
        ):
            raise SandboxBusy("有 Bash 作业正在执行或退出状态未知")
        if self.backend is not None and self.backend.has_unsettled_execution(principal, session_id):
            raise SandboxBusy("有 Bash 命令尚未确认退出")
        if self.backend is not None:
            self.backend.close_session(principal, session_id)

    def before_edit(self, scope: ExecutionScope) -> None:
        if scope.session_id is not None:
            self.retire_session(scope.principal, scope.session_id)
