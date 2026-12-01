from __future__ import annotations

import logging

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from personal_agent.adapters.web.routes._shared import (
    is_admin,
    resolve_principal,
)
from personal_agent.kernel.contracts.policy import EntryPolicyDenied
from personal_agent.kernel.contracts.scope import ExecutionScope
from personal_agent.orchestration.service import AgentService

logger = logging.getLogger(__name__)


class ToolDescriptionResponse(BaseModel):
    name: str
    description: str
    exposure: str = "public_agent"


class ToolExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kwargs: dict[str, object] = Field(default_factory=dict)


class ToolExecuteResponse(BaseModel):
    ok: bool
    data: object = None
    error: str | None = None


def register_system_routes(
    app: FastAPI,
    *,
    service: AgentService,
) -> None:
    @app.get("/api/health")
    def health() -> dict[str, object]:
        logger.debug("Health check requested")
        return service.health()

    @app.get("/api/tools", response_model=list[ToolDescriptionResponse])
    def list_tools() -> list[dict[str, object]]:
        specs = service.list_tools()
        return [
            {
                "name": s.name,
                "description": s.description,
                "exposure": s.governance.exposure,
            }
            for s in specs
        ]

    @app.get("/api/capabilities/inventory")
    def capability_inventory() -> dict[str, object]:
        return service.capability_inventory().model_dump(mode="json")

    @app.post("/api/tools/{name}/execute", response_model=ToolExecuteResponse)
    def execute_tool(
        name: str,
        body: ToolExecuteRequest,
        request: Request,
    ) -> dict[str, object]:
        principal = resolve_principal(request)
        try:
            result = service.execute_tool(
                name,
                body.kwargs,
                execution_scope=ExecutionScope(
                    principal=principal,
                    run_id=f"direct:{name}",
                    task_id=name,
                ),
                source_platform="web",
                admin_tool_access=is_admin(request),
            )
        except EntryPolicyDenied as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return {"ok": result.get("ok", False), "data": result.get("data"), "error": result.get("error")}
