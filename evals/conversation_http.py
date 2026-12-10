"""Shared production Web lifecycle and Conversation HTTP entry for public datasets."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterable, Iterator
from contextlib import closing, contextmanager
from hashlib import file_digest, sha256
import json
import mimetypes
import os
from pathlib import Path, PurePath
from runpy import run_path
import socket
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep
from typing import Any, BinaryIO, Literal, TYPE_CHECKING
from urllib.error import URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

import httpx
from pydantic import BaseModel

from personal_agent.adapters.web.auth import WEB_OWNER_PRINCIPAL
from personal_agent.adapters.web.routes.artifacts import ArtifactResourceView
from personal_agent.adapters.web.routes.conversation import (
    ConversationModelRetryResponse, ConversationTurnResponse, ObservedTurnResponse,
)
from personal_agent.adapters.web.routes.conversation_errors import conversation_failure_status_code
from personal_agent.application.conversation.models import ConversationMessage
from personal_agent.application.conversation.interaction_views import PlanReviewRequest
from personal_agent.application.conversation.session_inbox import FollowupInput, SessionInputReceipt, SteerInput
from personal_agent.kernel.contracts.scope import TurnId
from personal_agent.kernel.config_models import InteractionLoopConfig
from personal_agent.kernel.contracts.tool import ConversationToolProfile
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal

from .web_process import ActualWebProcess, record_server_process
from .session_observers import SessionObservers

if TYPE_CHECKING:
    from personal_agent.application.conversation import InteractionTrace
    from personal_agent.kernel.contracts.scope import ExecutionScope
    from personal_agent.orchestration.runtime import AgentRuntime
    from personal_agent.kernel.config import Settings
    from personal_agent.kernel.config_models import OpenAIConfig, StructuredConfig
    from personal_agent.kernel.contracts.resource import ResourceRef


ROOT = Path(__file__).resolve().parents[1]
UNVERIFIED_FLOW = "unverified_flow_capture"
TURNS_PATH = "/api/conversation/turns"


def request(
    base: str, path: str, payload: dict | None = None, *, timeout: float = 3, api_key: str | None = None,
) -> Any:
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if api_key is not None:
        headers["Authorization"] = f"Bearer {api_key}"
    req = Request(base + path, data=data, headers=headers)
    with urlopen(req, timeout=timeout) as response:
        return json.load(response)


def local_attachments(paths: Iterable[Path], *, directory: Path) -> Iterator[tuple[PurePath, BinaryIO]]:
    for path in paths:
        with path.open("rb") as content:
            yield path.relative_to(directory), content


def upload_attachments(
    base: str, files: Iterable[tuple[PurePath, BinaryIO]], *, manifest: Path, api_key: str,
) -> tuple[ResourceRef, ...]:
    """Register byte-exact originals through the same public upload used by callers."""
    headers = {"Authorization": f"Bearer {api_key}"}
    records = []
    refs = []
    with httpx.Client(base_url=base, headers=headers, timeout=3600) as client:
        for path, content in files:
            digest = file_digest(content, "sha256").hexdigest()
            size = content.seek(0, 2)
            content.seek(0)
            media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            response = client.post("/api/artifacts/upload", files={"file": (path.name, content, media_type)})
            response.raise_for_status()
            resource = ArtifactResourceView.model_validate_json(response.content).resource
            if resource.content_digest != digest or resource.size_bytes != size:
                raise ValueError(f"Artifact upload differs from source: {path.as_posix()}")
            records.append({"source_path": path.as_posix(), **resource.model_dump(mode="json")})
            refs.append(resource.resource_ref)
    manifest.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return tuple(dict.fromkeys(refs))


class EvalTurnRequest(FollowupInput):
    session_id: str


def inputs_path(session_id: str) -> str:
    return "/api/conversation/sessions/" + quote(session_id, safe="") + "/inputs"


def submit_input(base: str, session_id: str, body: FollowupInput | SteerInput, *,
                 timeout: float, api_key: str) -> httpx.Response:
    return httpx.post(base + inputs_path(session_id),
        json=body.model_dump(mode="json", exclude={"session_id"}),
        headers={"Authorization": f"Bearer {api_key}"}, timeout=timeout)


def observation_frames(base: str, session_id: str, *, deadline: float, api_key: str) -> Iterator[dict]:
    headers = {"Authorization": f"Bearer {api_key}", "Accept": "text/event-stream"}
    path = "/api/conversation/sessions/" + quote(session_id, safe="") + "/observe"
    cursor = None
    sequence = None
    with httpx.Client(base_url=base, headers=headers) as client:
        while monotonic() < deadline:
            try:
                params = {"after": cursor} if cursor else None
                with client.stream("GET", path, params=params, timeout=max(0.1, deadline - monotonic())) as stream:
                    stream.raise_for_status()
                    frame_type, wire_id, parts = "", "", []
                    for line in stream.iter_lines():
                        if monotonic() >= deadline:
                            raise TimeoutError(f"会话观察超过期限: {session_id}")
                        if line.startswith("id:"):
                            wire_id = line[3:].strip()
                        elif line.startswith("event:"):
                            frame_type = line[6:].strip()
                        elif line.startswith("data:"):
                            parts.append(line[5:].lstrip(" "))
                        elif not line and parts:
                            frame = json.loads("\n".join(parts))
                            if frame["session_id"] != session_id or frame["cursor"] != wire_id:
                                raise ValueError("观察端返回了不一致的会话身份")
                            if frame_type == "snapshot":
                                sequence = frame["as_of_seq"]
                            elif frame_type == "changes" and sequence is not None:
                                through = frame["through_seq"]
                                if through <= sequence:
                                    frame_type, wire_id, parts = "", "", []
                                    continue
                                commits = frame["items"]
                                if (frame["after_seq"] != sequence or len(commits) != through - sequence
                                        or any(item["seq"] != sequence + index for index, item in enumerate(commits, 1))):
                                    cursor, sequence = None, None
                                    break
                                sequence = through
                            else:
                                cursor, sequence = None, None
                                break
                            yield {"type": frame_type, **frame}
                            cursor = wire_id
                            frame_type, wire_id, parts = "", "", []
            except httpx.TransportError:
                if monotonic() >= deadline:
                    raise
                sleep(min(0.25, max(0, deadline - monotonic())))
    raise TimeoutError(f"会话观察超过期限: {session_id}")


def submit_turn(base: str, body: EvalTurnRequest, *, timeout: float, api_key: str,
                observation_sink: Callable[[dict], None] | None = None) -> httpx.Response:
    deadline = monotonic() + timeout
    response = submit_input(base, body.session_id, body, timeout=timeout, api_key=api_key)
    if not response.is_success:
        return response
    receipt = SessionInputReceipt.model_validate_json(response.content)
    target = receipt.bound_turn_id
    frames = observation_frames(base, body.session_id, deadline=deadline, api_key=api_key)
    with closing(frames):
        for frame in frames:
            if observation_sink is not None:
                observation_sink(frame)
            for item in frame["inputs"]:
                if item["client_request_id"] != body.client_request_id:
                    continue
                if item["state"] in {"withdrawn", "undelivered"}:
                    return httpx.Response(409, request=response.request, json={"detail": item["reason"] or item["state"]})
                if item["bound_turn_id"] is not None:
                    target = item["bound_turn_id"]
            if (result := _observed_response(frame, target, request=response.request)) is not None:
                return result
    raise RuntimeError("会话观察结束前目标轮次没有交付")


def interaction_path(session_id: str, turn_id: TurnId, request_id: str, *, approval: bool = False) -> str:
    scope = f"/api/conversation/sessions/{quote(session_id, safe='')}/turns/{quote(turn_id, safe='')}"
    action = "approvals/{}/decision" if approval else "questions/{}/answer"
    return scope + "/" + action.format(quote(request_id, safe=""))


def await_interaction_result(base: str, session_id: str, turn_id: TurnId, request_id: str,
                             *, timeout: float, api_key: str) -> httpx.Response:
    frames = observation_frames(base, session_id, deadline=monotonic() + timeout, api_key=api_key)
    with closing(frames):
        for frame in frames:
            result = _observed_response(frame, turn_id, request=httpx.Request("GET", base), answered=request_id)
            if result is not None:
                return result
    raise TimeoutError("等待原轮接续超时")


def _observed_response(frame: dict, turn_id: TurnId | None, *, request: httpx.Request,
                       answered: str | None = None) -> httpx.Response | None:
    item = next((value for value in frame["turns"] if value["turn_id"] == turn_id), None)
    if item is None:
        return None
    turn = ObservedTurnResponse.model_validate(item)
    pending = turn.pending_interaction
    if turn.disposition == "pending" or (pending is not None and pending.request_id == answered):
        return None
    if turn.failure is not None:
        return httpx.Response(conversation_failure_status_code(turn.failure), request=request,
            json={"detail": turn.failure.model_dump(mode="json", exclude_none=True)})
    reply = turn.active_reply
    if reply is None:
        raise RuntimeError("会话观察提交缺少当前回执消息")
    projected = ConversationTurnResponse(
        turn_id=turn.turn_id, session_id=frame["session_id"],
        message=ConversationMessage(role="assistant", content=pending.plan.markdown if isinstance(pending, PlanReviewRequest) else reply.text),
        disposition=turn.disposition, resources=turn.resources, pending_interaction=pending,
        plan_mode=turn.plan_mode, todo=turn.todo,
    )
    return httpx.Response(200, request=request, json=projected.model_dump(mode="json", exclude_none=True))


def turn_path(turn_id: TurnId) -> str:
    return f"{TURNS_PATH}/{turn_id}"


def resume_turn(
    base: str, turn_id: TurnId, *, timeout: float, api_key: str,
) -> httpx.Response:
    deadline = monotonic() + timeout
    response = httpx.post(
        base + turn_path(turn_id) + "/resume",
        json={}, headers={"Authorization": f"Bearer {api_key}"}, timeout=timeout,
    )
    if response.status_code != 202:
        return response
    pending = ConversationModelRetryResponse.model_validate_json(response.content)
    if pending.turn_id != turn_id:
        raise RuntimeError("恢复端返回了不一致的轮次身份")
    with closing(observation_frames(base, pending.session_id, deadline=deadline, api_key=api_key)) as frames:
        for frame in frames:
            if (result := _observed_response(frame, turn_id, request=response.request)) is not None:
                return result
    raise RuntimeError("会话观察结束前恢复轮次没有交付")


def wait_for_product(base: str, process: ActualWebProcess, timeout: float) -> bool:
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if process.poll() is not None:
            return False
        try:
            if request(base, "/api/health")["status"] == "ok":
                return True
        except (URLError, ConnectionError):
            sleep(0.2)
    raise RuntimeError("Product Web process did not become ready")


class WebModelSettings(BaseModel):
    model: str
    provider: str | None
    provider_host: str | None
    timeout_seconds: float
    max_retries: int

    @classmethod
    def from_config(cls, config: OpenAIConfig | StructuredConfig) -> WebModelSettings:
        return cls(
            model=config.model,
            provider=config.provider,
            provider_host=urlsplit(config.base_url or "").hostname,
            timeout_seconds=config.timeout_seconds,
            max_retries=config.max_retries,
        )


class WebSessionEventHook(BaseModel):
    source: str
    archived_file: str
    sha256: str
    role: Literal["decision_preparation", "committed_observer"]


class WebSettingsSnapshot(BaseModel):
    structured: WebModelSettings
    openai: WebModelSettings
    budget: InteractionLoopConfig
    session_goal_enabled: bool
    conversation_tools: ConversationToolProfile = ConversationToolProfile()
    session_event_hooks: tuple[WebSessionEventHook, ...] = ()
    owner: AuthenticatedPrincipal | None = None
    skill_home: Path | None = None
    bundled_skill_root: Path | None = None


def _install_session_event_hooks(
    output: Path,
    paths: tuple[Path, ...],
    runtime: AgentRuntime,
) -> tuple[tuple[WebSessionEventHook, ...], SessionObservers | None]:
    if not paths:
        return (), None
    archive = output / "session-event-hooks"
    archive.mkdir()

    def read_trace(scope: ExecutionScope, revision: int | None) -> InteractionTrace | None:
        if revision is not None:
            return runtime.observed_turn_revision(scope, revision)
        return runtime.conversation_trace(scope.turn_id, principal=scope.principal)

    installed, observers = [], []
    for index, path in enumerate(paths, start=1):
        source = path.resolve(strict=True)
        if source.suffix.lower() != ".py" or not source.is_file():
            raise ValueError(f"Session event hook must be a Python file: {source}")
        content = source.read_bytes()
        snapshot = archive / f"{index:02d}-{source.name}"
        snapshot.write_bytes(content)
        exports = run_path(str(snapshot))
        if callable(ext := exports.get("build_decision_extension")):
            extension = ext(output, read_trace)
            runtime.add_decision_preparer(extension.prepare)
            runtime.add_loop_feedback_provider(extension.loop_feedback)
            role = "decision_preparation"
        elif callable(factory := exports.get("build_observer")):
            observers.append(factory(output, read_trace))
            role = "committed_observer"
        else:
            raise TypeError(f"Session hook must export build_observer or build_decision_extension: {source}")
        installed.append(WebSessionEventHook(
            source=str(source), archived_file=snapshot.relative_to(output).as_posix(), role=role,
            sha256=sha256(content).hexdigest(),
        ))
    return tuple(installed), SessionObservers(runtime, tuple(observers)) if observers else None


def _record_web_settings(
    directory: Path, settings: Settings, *, skill_home: Path, session_goal_enabled: bool,
    session_event_hooks: tuple[WebSessionEventHook, ...] = (),
) -> None:
    snapshot = WebSettingsSnapshot(
        structured=WebModelSettings.from_config(settings.structured),
        openai=WebModelSettings.from_config(settings.openai),
        budget=settings.interaction_loop,
        session_goal_enabled=session_goal_enabled,
        conversation_tools=settings.conversation_tools,
        session_event_hooks=session_event_hooks,
        owner=WEB_OWNER_PRINCIPAL,
        skill_home=skill_home,
        bundled_skill_root=settings.skill_root,
    )
    exclude = None if session_event_hooks else {"session_event_hooks"}
    (directory / "web-settings.json").write_text(
        snapshot.model_dump_json(indent=2, exclude=exclude) + "\n", encoding="utf-8",
    )


def effective_structured_model(directory: Path) -> str:
    return WebSettingsSnapshot.model_validate_json((directory / "web-settings.json").read_bytes()).structured.model


@contextmanager
def product(
    output: Path,
    env: dict[str, str],
    *,
    sdk_directory: Path | None = None,
    log_name: str = "web.log",
    turn_stopping_endpoint: str | None = None,
    session_event_hooks: tuple[Path, ...] = (),
    skill_home: Path | None = None,
    session_goal_enabled: bool = False,
    environment_tools: Path | None = None,
    shutdown_timeout_seconds: float = 15,
) -> Iterator[tuple[str, ActualWebProcess]]:
    log_path = output / log_name
    port_file = output / "web.port"
    stop_signal = output / "stop-web"
    skill_home = skill_home if skill_home is not None else output / "skill-home"
    skill_home.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable, "-B", "-X", "utf8", "-m", "evals.conversation_http", str(output),
        "--skill-home", str(skill_home.resolve()),
    ]
    if sdk_directory is not None:
        command.extend(("--sdk-directory", str(sdk_directory)))
    if environment_tools is not None:
        command.extend(("--environment-tools", str(environment_tools.resolve(strict=True))))
    if turn_stopping_endpoint is not None:
        command.extend(("--turn-stopping-endpoint", turn_stopping_endpoint))
    for hook in session_event_hooks:
        command.extend(("--session-event-hook", str(hook.resolve())))
    environment = {
        **env,
        "PERSONAL_AGENT_WEB_SESSION_GOAL": "enabled" if session_goal_enabled else "disabled",
        "PYTHONUTF8": "1",
        "PYTHON_DOTENV_DISABLED": "1",
        "PYTHONPATH": os.pathsep.join((str(ROOT), str(ROOT / "src"))),
    }
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            command, cwd=ROOT, env=environment, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
        )
        actual = None
        try:
            deadline = monotonic() + 45
            while not port_file.exists():
                if process.poll() is not None or monotonic() >= deadline:
                    raise RuntimeError(f"Product Web process did not bind a port. See {log_path}.")
                sleep(0.05)
            actual = ActualWebProcess(process, output / "server-process.json")
            port = int(port_file.read_text(encoding="ascii"))
            yield f"http://127.0.0.1:{port}", actual
        finally:
            try:
                stop_signal.touch()
                process.wait(timeout=shutdown_timeout_seconds)
            except subprocess.TimeoutExpired:
                if actual is None and (output / "server-process.json").is_file():
                    actual = ActualWebProcess(process, output / "server-process.json")
                if actual is not None:
                    actual.stop(deadline=monotonic() + 5)
                else:
                    process.kill()
                    process.wait(timeout=5)
                raise RuntimeError("Product did not shut down gracefully") from None
            finally:
                if actual is not None:
                    try:
                        if actual.poll() is None:
                            actual.stop(deadline=monotonic() + 5)
                            raise RuntimeError("Product launcher exited before the Web process")
                    finally:
                        actual.close()


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--sdk-directory", type=Path)
    parser.add_argument("--sdk-directory-mounted", action="store_true")
    parser.add_argument("--environment-tools", type=Path)
    parser.add_argument("--turn-stopping-endpoint")
    parser.add_argument("--session-event-hook", action="append", type=Path, default=[])
    parser.add_argument("--skill-home", type=Path, required=True)
    parser.add_argument("--listen-host", default="127.0.0.1")
    parser.add_argument("--listen-port", type=int, default=0)
    parser.add_argument("--public-origin")
    args = parser.parse_args()
    record_server_process(args.output / "server-process.json")

    with socket.socket() as listener:
        listener.bind((args.listen_host, args.listen_port))
        port = listener.getsockname()[1]
        os.environ["PERSONAL_AGENT_WEB_ORIGINS"] = args.public_origin or f"http://127.0.0.1:{port}"
        port_file = args.output / "web.port"
        pending = port_file.with_suffix(".tmp")
        pending.write_text(str(port), encoding="ascii")
        pending.replace(port_file)
        if args.sdk_directory is not None:
            from .sdk_capture import install_acceptance_observer

            install_acceptance_observer(args.sdk_directory, mounted=args.sdk_directory_mounted)
        from personal_agent.adapters.web.api import create_app

        app = create_app(skill_home=args.skill_home)
        context = app.state.context
        if args.environment_tools:
            # Task-environment bindings receive the authenticated caller from the normal gateway.
            install = run_path(str(args.environment_tools))["install_environment_tools"]
            install(context.service.runtime.tool_executor)
        hooks, observers = _install_session_event_hooks(args.output, tuple(args.session_event_hook), context.service.runtime)
        if args.turn_stopping_endpoint is not None:
            def notify_turn_stopping() -> None:
                httpx.post(args.turn_stopping_endpoint, timeout=15).raise_for_status()

            context.on_turn_stopping = notify_turn_stopping
        _record_web_settings(
            args.output, context.settings, skill_home=args.skill_home,
            session_goal_enabled=context.service.session_goal_enabled, session_event_hooks=hooks,
        )
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port))

        def shutdown() -> None:
            while not (args.output / "stop-web").exists():
                sleep(0.1)
            server.should_exit = True

        Thread(target=shutdown, daemon=True).start()
        try:
            server.run(sockets=[listener])
        finally:
            if observers is not None:
                observers.close()


if __name__ == "__main__":
    main()
