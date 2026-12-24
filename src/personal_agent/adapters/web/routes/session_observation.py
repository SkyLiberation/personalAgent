from __future__ import annotations

import asyncio
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from personal_agent.application.conversation import (
    ConversationOperationNotFound,
)
from personal_agent.application.conversation.observation.session_observation import (
    ObservationCursorError,
    ObservationSnapshot,
    SessionIdle,
)
from personal_agent.kernel.contracts.policy import EntryPolicyDenied
from personal_agent.plugins.api.session_controller.controller import SessionController

from ._shared import resolve_principal
from .conversation import (
    WebSessionId,
    observed_turn_response,
    session_errors,
)
from .entry_serializers import sse_event


def observation_event(frame) -> str:
    payload = frame.model_dump(mode="json", exclude={"turns"})
    payload["turns"] = [
        observed_turn_response(turn).model_dump(mode="json") for turn in frame.turns
    ]
    if frame.goal is not None:
        payload["goal"] = frame.goal.tool_value()
    kind = "snapshot" if isinstance(frame, ObservationSnapshot) else "changes"
    return f"id: {frame.cursor}\n" + sse_event(kind, payload)


def register_session_observation_routes(
    app: FastAPI, controller: SessionController
) -> None:
    @app.post("/api/sessions/{session_id}/wait", response_model=SessionIdle)
    async def wait_session(
        session_id: WebSessionId,
        request: Request,
        timeout_seconds: Annotated[
            float | None, Query(gt=0, allow_inf_nan=False)
        ] = None,
    ):
        principal = resolve_principal(request)

        async def disconnected():
            while (await request.receive())["type"] != "http.disconnect":
                pass

        waiter = asyncio.create_task(controller.observation.wait(principal, session_id))
        disconnect = asyncio.create_task(disconnected())
        try:
            with session_errors():
                done, _ = await asyncio.wait(
                    (waiter, disconnect),
                    timeout=timeout_seconds,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if waiter in done:
                    return waiter.result()
                if disconnect in done:
                    raise HTTPException(499, detail="等待连接已关闭")
                raise HTTPException(408, detail="会话等待超过期限")
        finally:
            for task in (waiter, disconnect):
                task.cancel()
            await asyncio.gather(waiter, disconnect, return_exceptions=True)

    @app.get("/api/sessions/{session_id}/observe")
    async def observe_session(
        session_id: WebSessionId,
        request: Request,
        after: Annotated[str | None, Query(max_length=100)] = None,
    ):
        headers = request.headers.getlist("last-event-id")
        if (
            len(headers) > 1
            or len(request.query_params.getlist("after")) > 1
            or (after is not None and headers and after != headers[0])
        ):
            raise HTTPException(400, detail="会话游标冲突。")
        cursor = after if after is not None else (headers[0] if headers else None)
        principal = resolve_principal(request)
        stream = controller.observation.follow(principal, session_id, cursor)
        try:
            with session_errors():
                first = await anext(stream)
        except ObservationCursorError as exc:
            raise HTTPException(400, detail="无效的会话游标。") from exc

        async def events():
            try:
                yield (
                    observation_event(first) if first is not None else ": observing\n\n"
                )
                async for frame in stream:
                    yield (
                        observation_event(frame)
                        if frame is not None
                        else ": observing\n\n"
                    )
            except (EntryPolicyDenied, ConversationOperationNotFound, PermissionError):
                return
            finally:
                await stream.aclose()

        async def close_stream() -> None:
            await stream.aclose()

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            background=BackgroundTask(close_stream),
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
