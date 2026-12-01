from __future__ import annotations

from collections.abc import Mapping

from fastapi import HTTPException, Request
from fastapi.routing import APIRoute
from starlette._utils import get_route_path

_RETIRED = {"tenant_id", "user_id"}
_AUDIT_FILTER_PATHS = {"/api/audit/events", "/api/audit/policy-decisions"}


class OwnerRequestRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def reject_retired_identity(request: Request):
            path = get_route_path(request.scope)
            if not path.startswith("/api/") or path == "/api/health":
                return await handle(request)
            retired_query_fields = _RETIRED - {"user_id"} if path in _AUDIT_FILTER_PATHS else _RETIRED
            _reject(request.query_params, retired_query_fields)
            content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
            if content_type in {"multipart/form-data", "application/x-www-form-urlencoded"}:
                form = await request.form()
                try:
                    _reject(form)
                    return await handle(request)
                finally:
                    await form.close()
            if content_type == "application/json" or content_type.endswith("+json") or not content_type:
                try:
                    body = await request.json()
                except ValueError:
                    body = None
                if isinstance(body, dict):
                    _reject(body)
            return await handle(request)

        return reject_retired_identity


def _reject(data: Mapping, retired_fields: set[str] = _RETIRED) -> None:
    if retired_fields.intersection(data):
        raise HTTPException(status_code=422, detail="Web 请求不得指定调用者身份字段。")
