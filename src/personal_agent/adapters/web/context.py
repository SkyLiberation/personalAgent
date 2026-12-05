from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI

from personal_agent.adapters.feishu import FeishuService
from personal_agent.infra.skill_files import load_skill_catalog
from personal_agent.infra.storage.postgres_common import close_postgres_connection_pools
from personal_agent.kernel.config import Settings
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.orchestration.service import AgentService


@dataclass(slots=True)
class WebAppContext:
    settings: Settings
    service: AgentService
    feishu_service: FeishuService
    on_turn_stopping: Callable[[], None] | None = None

    def attach_to(self, app: FastAPI) -> None:
        app.state.context = self
        app.state.service = self.service

    def startup(self) -> None:
        self.service.runtime.set_web_turn_stopping(self.on_turn_stopping)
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
    workspace = settings.workspace_changes
    if workspace is not None and workspace.principal != owner:
        raise ValueError("工作区授权主体须为 personal-agent:owner。")
    catalog = load_skill_catalog(settings.skill_root, owner=owner, user_home=skill_home, scopes=settings.skill_scopes)
    service = AgentService(settings, skill_catalog=catalog, host_web_goals=True)
    try:
        return WebAppContext(
            settings=settings,
            service=service,
            feishu_service=FeishuService(settings, service),
        )
    except BaseException:
        service.close()
        raise
