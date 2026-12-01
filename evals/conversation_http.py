"""Shared production Web lifecycle and Conversation HTTP entry for public datasets."""

from __future__ import annotations

import argparse
from collections.abc import Iterable, Iterator
from contextlib import AbstractContextManager, contextmanager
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
from typing import Any, BinaryIO, TYPE_CHECKING
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

import httpx
from pydantic import BaseModel

from personal_agent.adapters.web.auth import WEB_OWNER_PRINCIPAL
from personal_agent.adapters.web.routes.artifacts import ArtifactResourceView
from personal_agent.kernel.config_models import InteractionLoopConfig
from personal_agent.kernel.contracts.tool import ConversationToolProfile
from personal_agent.kernel.contracts.goal import ConversationGoalMode
from personal_agent.kernel.contracts.scope import AuthenticatedPrincipal
from personal_agent.kernel.feature_flags import FeatureFlags

from .web_process import ActualWebProcess, record_server_process

if TYPE_CHECKING:
    from personal_agent.adapters.web.routes.conversation import ConversationTurnRequest, TurnId
    from personal_agent.application.conversation import InteractionTrace
    from personal_agent.kernel.contracts.scope import ExecutionScope
    from personal_agent.orchestration.runtime import AgentRuntime
    from personal_agent.kernel.config import Settings
    from personal_agent.kernel.config_models import OpenAIConfig, StructuredConfig
    from personal_agent.kernel.contracts.resource import ResourceRef


ROOT = Path(__file__).resolve().parents[1]
UNVERIFIED_FLOW = "unverified_flow_capture"
TURNS_PATH = "/api/conversation/turns"


def benchmark_feature_flags(flags: FeatureFlags) -> FeatureFlags:
    return flags.model_copy(update={
        "goal_verification": False,
        "answer_verification": False,
    })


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


def submit_turn(
    base: str, body: ConversationTurnRequest, *, timeout: float, api_key: str,
) -> httpx.Response:
    headers = {"Authorization": f"Bearer {api_key}"}
    return httpx.post(
        base + TURNS_PATH, json=body.model_dump(mode="json"), headers=headers, timeout=timeout,
    )


def stream_turn(
    base: str, body: ConversationTurnRequest, *, timeout: float, api_key: str,
) -> AbstractContextManager[httpx.Response]:
    return httpx.stream(
        "POST", base + TURNS_PATH, json=body.model_dump(mode="json"), timeout=timeout,
        headers={"Authorization": f"Bearer {api_key}", "Accept": "text/event-stream"},
    )


def turn_path(turn_id: TurnId) -> str:
    return f"{TURNS_PATH}/{turn_id}"


def resume_turn(
    base: str, turn_id: TurnId, *, timeout: float, api_key: str,
) -> httpx.Response:
    return httpx.post(
        base + turn_path(turn_id) + "/resume",
        json={}, headers={"Authorization": f"Bearer {api_key}"}, timeout=timeout,
    )


def wait_for_product(base: str, process: ActualWebProcess, timeout: float) -> bool:
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if process.poll() is not None:
            return False
        try:
            if request(base, "/api/health")["status"] == "ok":
                return True
        except URLError:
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


class WebSettingsSnapshot(BaseModel):
    structured: WebModelSettings
    openai: WebModelSettings
    budget: InteractionLoopConfig
    feature_flags: FeatureFlags
    conversation_tools: ConversationToolProfile = ConversationToolProfile()
    conversation_goal_mode: ConversationGoalMode = ConversationGoalMode.ENABLED
    session_event_hooks: tuple[WebSessionEventHook, ...] = ()
    owner: AuthenticatedPrincipal | None = None
    skill_home: Path | None = None
    bundled_skill_root: Path | None = None


def _install_session_event_hooks(
    output: Path,
    paths: tuple[Path, ...],
    runtime: AgentRuntime,
) -> tuple[WebSessionEventHook, ...]:
    if not paths:
        return ()
    archive = output / "session-event-hooks"
    archive.mkdir()

    def read_trace(scope: ExecutionScope) -> InteractionTrace | None:
        return runtime.conversation_trace(scope.turn_id, principal=scope.principal)

    installed = []
    for index, path in enumerate(paths, start=1):
        source = path.resolve(strict=True)
        if source.suffix.lower() != ".py" or not source.is_file():
            raise ValueError(f"Session event hook must be a Python file: {source}")
        content = source.read_bytes()
        snapshot = archive / f"{index:02d}-{source.name}"
        snapshot.write_bytes(content)
        build_listener = run_path(str(snapshot)).get("build_listener")
        if not callable(build_listener):
            raise TypeError(f"Session event hook must define build_listener(output, read_trace): {source}")
        listener = build_listener(output, read_trace)
        if not callable(listener):
            raise TypeError(f"Session event hook factory must return a listener: {source}")
        feedback = getattr(listener, "loop_feedback", None)
        if feedback is not None:
            if not callable(feedback):
                raise TypeError(f"Session event hook loop_feedback must be callable: {source}")
            runtime.add_loop_feedback_provider(feedback)
        runtime.add_session_event_listener(listener)
        installed.append(WebSessionEventHook(
            source=str(source), archived_file=snapshot.relative_to(output).as_posix(),
            sha256=sha256(content).hexdigest(),
        ))
    return tuple(installed)


def _record_web_settings(
    directory: Path, settings: Settings, *, skill_home: Path, session_event_hooks: tuple[WebSessionEventHook, ...] = (),
) -> None:
    snapshot = WebSettingsSnapshot(
        structured=WebModelSettings.from_config(settings.structured),
        openai=WebModelSettings.from_config(settings.openai),
        budget=settings.interaction_loop,
        feature_flags=settings.feature_flags,
        conversation_tools=settings.conversation_tools,
        conversation_goal_mode=settings.conversation_goal_mode,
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
    if turn_stopping_endpoint is not None:
        command.extend(("--turn-stopping-endpoint", turn_stopping_endpoint))
    for hook in session_event_hooks:
        command.extend(("--session-event-hook", str(hook.resolve())))
    environment = {
        **env,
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
                process.wait(timeout=15)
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
    parser.add_argument("--turn-stopping-endpoint")
    parser.add_argument("--session-event-hook", action="append", type=Path, default=[])
    parser.add_argument("--skill-home", type=Path, required=True)
    args = parser.parse_args()
    record_server_process(args.output / "server-process.json")

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        os.environ["PERSONAL_AGENT_WEB_ORIGINS"] = f"http://127.0.0.1:{port}"
        port_file = args.output / "web.port"
        pending = port_file.with_suffix(".tmp")
        pending.write_text(str(port), encoding="ascii")
        pending.replace(port_file)
        if args.sdk_directory is not None:
            from .sdk_capture import install_acceptance_observer

            install_acceptance_observer(args.sdk_directory)
        from personal_agent.adapters.web.api import create_app

        app = create_app(skill_home=args.skill_home)
        context = app.state.context
        hooks = _install_session_event_hooks(args.output, tuple(args.session_event_hook), context.service.runtime)
        if args.turn_stopping_endpoint is not None:
            def notify_turn_stopping() -> None:
                httpx.post(args.turn_stopping_endpoint, timeout=15).raise_for_status()

            context.on_turn_stopping = notify_turn_stopping
        _record_web_settings(args.output, context.settings, skill_home=args.skill_home, session_event_hooks=hooks)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port))

        def shutdown() -> None:
            while not (args.output / "stop-web").exists():
                sleep(0.1)
            server.should_exit = True

        Thread(target=shutdown, daemon=True).start()
        server.run(sockets=[listener])


if __name__ == "__main__":
    main()
