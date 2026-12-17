from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI

from personal_agent.adapters.feishu import FeishuService
from personal_agent.application.conversation.skills import WebAccount
from personal_agent.infra.storage.postgres_common import close_postgres_connection_pools
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.orchestration.service import AgentService


@dataclass(slots=True)
class WebAppContext:
    settings: Settings
    service: AgentService
    feishu_service: FeishuService

    def attach_to(self, app: FastAPI) -> None:
        app.state.context = self
        app.state.service = self.service

    def startup(self) -> None:
        self.service.startup()
        self.feishu_service.start_event_listener()

    def shutdown(self) -> None:
        with ExitStack() as shutdown:
            shutdown.callback(close_postgres_connection_pools)
            shutdown.callback(self.service.close)
            self.feishu_service.drain_event_messages()


def build_web_app_context(
    settings: Settings, *, owner: AuthenticatedPrincipal, skill_home: Path,
) -> WebAppContext:
    service = AgentService(settings, web_account=WebAccount(owner, skill_home), host_web_sessions=True)
    try:
        return WebAppContext(
            settings=settings,
            service=service,
            feishu_service=FeishuService(settings, service),
        )
    except BaseException:
        service.close()
        raise
