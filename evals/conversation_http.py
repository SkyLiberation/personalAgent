"""Shared production Web lifecycle and Conversation HTTP entry for public datasets."""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import socket
import subprocess
import sys
from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack, closing, contextmanager
from hashlib import file_digest, sha256
from pathlib import Path, PurePath
from threading import Thread
from uuid import uuid4
from time import monotonic, sleep
from typing import TYPE_CHECKING, Any, BinaryIO, Literal
from urllib.error import URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

import httpx
from pydantic import BaseModel, Field

from personal_agent.plugins.api.session_controller.contracts import CreatedSession
from personal_agent.plugins.core.session_data.identity import web_session_id

from personal_agent.adapters.web.auth import WEB_OWNER_PRINCIPAL
from personal_agent.adapters.web.routes.artifacts import ArtifactResourceView
from personal_agent.adapters.web.routes.conversation import (
    ConversationModelRetryResponse,
    ConversationTurnResponse,
    ObservedTurnResponse,
)
from personal_agent.adapters.web.routes.conversation_errors import (
    conversation_failure_status_code,
)
from personal_agent.application.conversation.interaction_views import PlanReviewRequest
from personal_agent.application.conversation.models import ConversationMessage, ConversationTurnDisposition
from personal_agent.application.conversation.observation.session_observation import SessionIdle
from personal_agent.application.conversation.session_inbox import (
    FollowupInput,
    SessionInputReceipt,
    SteerInput,
)
from personal_agent.kernel.config_models import DEFAULT_PLUGINS, InteractionLoopConfig, Profile
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal, TurnId
from personal_agent.kernel.contracts.tool import AgentPreset, ConversationToolProfile

from .session_observers import SessionObservers
from .web_process import ActualWebProcess, record_server_process

if TYPE_CHECKING:
    from personal_agent.kernel.config import Settings
    from personal_agent.kernel.config_models import OpenAIConfig, StructuredConfig
    from personal_agent.kernel.contracts.resource import ResourceRef
    from personal_agent.orchestration.runtime import AgentRuntime


ROOT = Path(__file__).resolve().parents[1]
# Benchmark quotas are independent of the product defaults.
EVAL_PROFILE = Profile(plugins=("budget", *DEFAULT_PLUGINS))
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
    # Keep dataset media types independent of OS file associations (e.g. Excel on Windows).
    media_types = mimetypes.MimeTypes()
    with httpx.Client(base_url=base, headers=headers, timeout=3600) as client:
        for path, content in files:
            digest = file_digest(content, "sha256").hexdigest()
            size = content.seek(0, 2)
            content.seek(0)
            media_type = media_types.guess_type(path.name)[0] or "application/octet-stream"
            response = client.post("/api/artifacts/upload", files={"file": (path.name, content, media_type)})
            response.raise_for_status()
            resource = ArtifactResourceView.model_validate_json(response.content).resource
            if resource.content_digest != digest or resource.size_bytes != size:
                raise ValueError(f"Artifact upload differs from source: {path.as_posix()}")
            records.append({"source_path": path.as_posix(), **resource.model_dump(mode="json")})
            refs.append(resource.resource_ref)
    manifest.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return tuple(dict.fromkeys(refs))


class EvalSession(BaseModel, frozen=True):
    """Pre-bind workspace coordinates, then verify identity against the real Web creation receipt."""

    request_id: str = Field(default_factory=lambda: uuid4().hex)

    @property
    def session_id(self) -> str:
        return web_session_id(WEB_OWNER_PRINCIPAL, self.request_id)

    def create(self, base: str, api_key: str) -> str:
        result = CreatedSession.model_validate(request(
            base, "/api/sessions", {"client_request_id": self.request_id}, api_key=api_key, timeout=30,
        ))
        if result.session_id != self.session_id:
            raise RuntimeError("Web 创建回执与预绑定的会话身份不一致")
        return result.session_id


class EvalTurnRequest(FollowupInput):
    session_id: str


class EvalSessionIdle(SessionIdle):
    """An accepted benchmark prompt must have a root turn at settlement."""

    turn_id: TurnId
    disposition: ConversationTurnDisposition


def inputs_path(session_id: str) -> str:
    return "/api/sessions/" + quote(session_id, safe="") + "/inputs"


def submit_input(base: str, session_id: str, body: FollowupInput | SteerInput, *,
                 timeout: float, api_key: str) -> httpx.Response:
    return httpx.post(base + inputs_path(session_id),
        json=body.model_dump(mode="json", exclude={"session_id"}),
        headers={"Authorization": f"Bearer {api_key}"}, timeout=timeout)


def submit_session_input(base: str, body: EvalTurnRequest, *, timeout: float, api_key: str) -> SessionInputReceipt:
    """Submit one prompt for a session-tree run, including inputs initially queued."""
    response = submit_input(base, body.session_id, body, timeout=timeout, api_key=api_key)
    receipt = SessionInputReceipt.model_validate_json(response.raise_for_status().content)
    if (receipt.session_id, receipt.client_request_id, receipt.mode) != (
        body.session_id, body.client_request_id, body.mode,
    ):
        raise ValueError("输入回执与提交请求不匹配")
    if receipt.state in {"withdrawn", "undelivered"}:
        raise RuntimeError(receipt.reason or receipt.state)
    return receipt


def wait_for_session(base: str, receipt: SessionInputReceipt, *, timeout: float, api_key: str) -> EvalSessionIdle:
    """Join the root and its managed work. A child delivery may start a later root turn."""
    if timeout <= 0:
        raise TimeoutError("会话等待超过期限")
    path = "/api/sessions/" + quote(receipt.session_id, safe="") + "/wait"
    # The server owns the wait deadline. Allow its final response to reach the client.
    response = httpx.post(base + path, headers={"Authorization": f"Bearer {api_key}"},
                          params={"timeout_seconds": timeout}, timeout=timeout + 15)
    if response.status_code == 408:
        raise TimeoutError("会话等待超过期限")
    idle = EvalSessionIdle.model_validate_json(response.raise_for_status().content)
    if idle.session_id != receipt.session_id or idle.disposition == "waiting_results":
        raise ValueError("会话空闲回执缺少本题已收尾的根轮次")
    return idle


def observation_frames(base: str, session_id: str, *, deadline: float, api_key: str) -> Iterator[dict]:
    headers = {"Authorization": f"Bearer {api_key}", "Accept": "text/event-stream"}
    path = "/api/sessions/" + quote(session_id, safe="") + "/observe"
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
    scope = f"/api/sessions/{quote(session_id, safe='')}/turns/{quote(turn_id, safe='')}"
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
    base: str, session_id: str, turn_id: TurnId, *, timeout: float, api_key: str,
) -> httpx.Response:
    deadline = monotonic() + timeout
    response = httpx.post(
        base + f"/api/sessions/{quote(session_id, safe='')}/turns/{quote(turn_id, safe='')}/resume",
        json={}, headers={"Authorization": f"Bearer {api_key}"}, timeout=timeout,
    )
    if response.status_code != 202:
        return response
    pending = ConversationModelRetryResponse.model_validate_json(response.content)
    if (pending.session_id, pending.turn_id) != (session_id, turn_id):
        raise RuntimeError("恢复端返回了不一致的轮次身份")
    return await_turn(base, pending.session_id, turn_id, deadline=deadline, api_key=api_key, request=response.request)


def await_turn(base: str, session_id: str, turn_id: TurnId, *, deadline: float,
               api_key: str, request: httpx.Request) -> httpx.Response:
    """Join an already accepted turn, including a turn resumed by the host on startup."""
    with closing(observation_frames(base, session_id, deadline=deadline, api_key=api_key)) as frames:
        for frame in frames:
            if (result := _observed_response(frame, turn_id, request=request)) is not None:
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
    stream_idle_timeout_seconds: float | None = None
    max_retries: int

    @classmethod
    def from_config(cls, config: OpenAIConfig | StructuredConfig) -> WebModelSettings:
        from personal_agent.kernel.config_models import StructuredConfig

        return cls(
            model=config.model,
            provider=config.provider,
            provider_host=urlsplit(config.base_url or "").hostname,
            timeout_seconds=config.timeout_seconds,
            stream_idle_timeout_seconds=config.stream_idle_timeout_seconds if isinstance(config, StructuredConfig) else None,
            max_retries=config.max_retries,
        )


ObserverName = Literal["timeline", "analysis"]


class WebProfile(BaseModel):
    """Record the selected declarations without serializing private plugin options."""

    plugins: tuple[str, ...]
    roots: tuple[str, ...]
    presets: tuple[AgentPreset, ...]

    @classmethod
    def capture(cls, profile: Profile) -> "WebProfile":
        return cls(plugins=profile.plugins, roots=profile.root_ids,
                   presets=tuple(preset.binding() for preset in profile.compositions))


class WebSettingsSnapshot(BaseModel):
    structured: WebModelSettings
    openai: WebModelSettings
    budget: InteractionLoopConfig
    session_goal_enabled: bool
    conversation_tools: ConversationToolProfile = ConversationToolProfile()
    profile: WebProfile
    observers: tuple[ObserverName, ...] = ()
    owner: AuthenticatedPrincipal | None = None
    skill_home: Path | None = None
    bundled_skill_root: Path | None = None


def observe_sessions(output: Path, names: tuple[ObserverName, ...], runtime: AgentRuntime, stack: ExitStack) -> None:
    """Read-only collectors consume authenticated projections, outside synchronous agent hooks."""
    if len(names) != len(set(names)):
        raise ValueError("不能重复选择同一观察者")
    consumers = []
    for name in names:
        if name == "timeline":
            from .event_timeline import build_event_observer

            consume = build_event_observer(output)
            stack.enter_context(runtime.observe_live(WEB_OWNER_PRINCIPAL, consume))
        elif name == "analysis":
            from .data_analysis_verifier import build_observer

            consume = build_observer(output)
        else:
            raise ValueError(f"未知评测观察者 {name}")
        consumers.append(consume)
    if consumers:
        stack.callback(SessionObservers(runtime, tuple(consumers)).close)


def _record_web_settings(
    directory: Path, settings: Settings, *, skill_home: Path, session_goal_enabled: bool,
    observers: tuple[ObserverName, ...],
) -> None:
    snapshot = WebSettingsSnapshot(
        structured=WebModelSettings.from_config(settings.structured),
        openai=WebModelSettings.from_config(settings.openai),
        budget=settings.interaction_loop,
        session_goal_enabled=session_goal_enabled,
        conversation_tools=settings.conversation_tools,
        profile=WebProfile.capture(settings.profile), observers=observers,
        owner=WEB_OWNER_PRINCIPAL,
        skill_home=skill_home,
        bundled_skill_root=settings.skill_root,
    )
    (directory / "web-settings.json").write_text(
        snapshot.model_dump_json(indent=2) + "\n", encoding="utf-8",
    )


def effective_structured_model(directory: Path) -> str:
    return WebSettingsSnapshot.model_validate_json((directory / "web-settings.json").read_bytes()).structured.model


def extension_sources() -> tuple[Path, ...]:
    """Sources for reproducing the installed evaluation package and read-only observers."""
    directory = ROOT / "evals"
    return (
        directory / "plugins/pyproject.toml", *sorted(directory.glob("plugins/pa_eval_plugins/*.py")),
        *sorted(directory.glob("data_analysis_*.py")), directory / "event_timeline.py",
        directory / "session_observers.py",
    )


@contextmanager
def product(
    output: Path,
    env: dict[str, str],
    *,
    sdk_directory: Path | None = None,
    log_name: str = "web.log",
    plugins: tuple[str, ...] = (),
    observers: tuple[ObserverName, ...] = (),
    skill_home: Path | None = None,
    session_goal_enabled: bool = False,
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
    for name in observers:
        command.extend(("--observer", name))
    if plugins and "PERSONAL_AGENT_PROFILE" in env:
        raise ValueError("指定完整 Profile 后请直接在 Profile 中声明评测插件")
    profile = (Profile.model_validate_json(env["PERSONAL_AGENT_PROFILE"]) if "PERSONAL_AGENT_PROFILE" in env
               else Profile(plugins=(*EVAL_PROFILE.plugins, *plugins)))
    if set(profile.plugins).difference(EVAL_PROFILE.plugins) or observers:
        hashes = {path.relative_to(ROOT).as_posix(): sha256(path.read_bytes()).hexdigest()
                  for path in extension_sources()}
        (output / "extension-sources.json").write_text(json.dumps(hashes, indent=2) + "\n", encoding="utf-8")
    environment = {
        **env,
        "PERSONAL_AGENT_PROFILE": profile.model_dump_json(),
        "PERSONAL_AGENT_EVAL_OUTPUT": str(output.resolve()),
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
    parser.add_argument("--observer", action="append", choices=("timeline", "analysis"), default=[])
    parser.add_argument("--skill-home", type=Path, required=True)
    parser.add_argument("--listen-host", default="127.0.0.1")
    parser.add_argument("--listen-port", type=int, default=0)
    parser.add_argument("--public-origin")
    args = parser.parse_args()
    # The Linux container enters main directly, without the host product() launcher.
    os.environ.setdefault("PERSONAL_AGENT_PROFILE", EVAL_PROFILE.model_dump_json())
    record_server_process(args.output / "server-process.json")

    with socket.socket() as listener, ExitStack() as stack:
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
        stack.callback(context.service.close)
        observers = tuple(args.observer)
        observe_sessions(args.output, observers, context.service.runtime, stack)
        _record_web_settings(
            args.output, context.settings, skill_home=args.skill_home,
            session_goal_enabled=context.service.session_goal_enabled, observers=observers,
        )
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port))

        def shutdown() -> None:
            while not (args.output / "stop-web").exists():
                sleep(0.1)
            server.should_exit = True

        Thread(target=shutdown, daemon=True).start()
        server.run(sockets=[listener])


if __name__ == "__main__":
    main()
