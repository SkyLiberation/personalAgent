"""Launch the ordinary Conversation Web entry with an isolated native Linux Bash workspace."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep


IMAGE = "personal-agent-conversation-linux:local"
ROOT = Path(__file__).resolve().parents[1]
PORT = 8000


def _serve(session: str) -> None:
    os.chdir("/private/app")
    os.environ.update(json.load(sys.stdin))
    from personal_agent.adapters.web.auth import WEB_OWNER_PRINCIPAL
    from personal_agent.application.bash_execution.models import BashExecutionSettings
    from personal_agent.application.workspace.sandbox import WorkspaceBinding, WorkspaceDirectoryBinding
    from personal_agent.infra.workspace.deployment import WorkspaceDeployment
    from evals.conversation_http import main

    run = Path("/private/run")
    root = os.environ["PERSONAL_AGENT_EVAL_ROOT"]
    binding = WorkspaceBinding(
        id=session, session_id=session, principal=WEB_OWNER_PRINCIPAL,
        default_mode="workspace-write", maximum_mode="workspace-write",
        directory=WorkspaceDirectoryBinding(
            host_path=Path(root), root=root, access="workspace-write",
        ),
    )
    deployment = run / "workspace-sandbox.json"
    deployment.write_text(WorkspaceDeployment(
        bindings=(binding,), bash=BashExecutionSettings(
            binding_id=session, allow_network=False, hidden_directories=(Path("/private"), Path("/sys")),
            max_total_tokens=int(os.environ["PERSONAL_AGENT_EVAL_TASK_TOKENS"]),
            max_execution_seconds=int(os.environ["PERSONAL_AGENT_EVAL_TASK_TIMEOUT"]),
            turn_timeout_seconds=int(os.environ["PERSONAL_AGENT_EVAL_TIMEOUT"]),
        ),
    ).model_dump_json(indent=2), encoding="utf-8")
    os.environ.update(
        PERSONAL_AGENT_WORKSPACE_SANDBOX_CONFIG=str(deployment),
        PERSONAL_AGENT_DATA_DIR="/private/data",
        PERSONAL_AGENT_E2E_TRACE_DIR=str(run / "e2e"),
        PERSONAL_AGENT_PRODUCT_EVIDENCE_DIR=str(run / "evidence"),
    )
    home = Path("/private/home")
    if not home.exists():
        home = run / "skill-home"
        home.mkdir()
    sys.argv = [sys.argv[0], str(run), "--sdk-directory", "/private/sdk", "--sdk-directory-mounted",
                "--skill-home", str(home), "--listen-host", "0.0.0.0", "--listen-port", str(PORT),
                "--public-origin", os.environ["PERSONAL_AGENT_WEB_ORIGINS"]]
    main()


def tool_runtime(image: str) -> str:
    """Layer the locked Web interpreter over the benchmark's own offline tools."""
    return subprocess.check_output(
        ["docker", "build", "-q", "--build-arg", f"TOOL_IMAGE={image}", "-"],
        input=Path(__file__).with_name("linux-tools.Dockerfile").read_bytes(),
    ).decode().strip()


@contextmanager
def linux_product(
    output: Path, env: dict[str, str], session_id: str, *, timeout: int = 1200, image: str = IMAGE,
    volume: str | None = None, root: str = "/workspace/shared",
    readonly: tuple[tuple[Path, str], ...] = (), task_timeout: int | None = None, task_tokens: int | None = None,
):
    """Expose the authenticated Web API on a random host loopback port; never mount the episode root."""
    output = output.resolve()
    command = [
        "docker", "create", "-i", "--init", "--user", "65534:65534" if volume else "1000:1000", "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges", "--security-opt", "seccomp=unconfined",
        "--security-opt", "apparmor=unconfined", "--pids-limit", "512", "--read-only",
        "--tmpfs", "/tmp", "--tmpfs", "/private/app/log", "-v", "/private/data", "-p", f"127.0.0.1::{PORT}",
        "-e", "PYTHONPATH=/private/app:/private/app/src", "-e", "HOME=/tmp",
    ]
    data = output / "product-data"
    data.mkdir()
    directories = [(output / "web", "/private/run"), (output / "sdk", "/private/sdk")]
    if volume:
        mount_root = root.rsplit("/", 1)[0]
        command.extend(["--mount", f"type=volume,source={volume},target={mount_root},volume-nocopy", "-w", root])
    else:
        directories.append((output / "bash-workspace", root))
    for directory, remote in directories:
        directory.mkdir(exist_ok=remote == root)
        directory.chmod(0o777)
        command.extend(["-v", f"{directory}:{remote}:rw"])
    for source, target in readonly:
        command.extend(["-v", f"{source.resolve(strict=True)}:{target}:ro"])
    command.extend(["-v", f"{ROOT / 'src'}:/private/app/src:ro"])
    for name in ("linux_product.py", "conversation_http.py", "web_process.py", "session_observers.py", "sdk_capture.py"):
        command.extend(["-v", f"{ROOT / 'evals' / name}:/private/app/evals/{name}:ro"])
    command.extend([image, "/opt/runtime/.venv/bin/python", "-m", "evals.linux_product", session_id])
    container = subprocess.check_output(command, text=True).strip()
    try:
        config = {name: value for name, value in env.items()
                  if name.startswith(("PERSONAL_AGENT_", "STRUCTURED_", "OPENAI_"))}
        config.update(
            PERSONAL_AGENT_WEB_SESSION_GOAL="disabled", PERSONAL_AGENT_EVAL_TIMEOUT=str(timeout),
            PERSONAL_AGENT_EVAL_ROOT=root, PERSONAL_AGENT_EVAL_TASK_TIMEOUT=str(task_timeout or timeout),
            PERSONAL_AGENT_EVAL_TASK_TOKENS=str(task_tokens or env["PERSONAL_AGENT_INTERACTION_MAX_TOTAL_TOKENS"]),
        )
        with (output / "web.log").open("wb") as log, subprocess.Popen(
            ["docker", "start", "-ai", container], stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
        ) as process:
            try:
                # The attached docker start process and the port allocation are asynchronous.
                deadline = monotonic() + 45
                while process.poll() is None and monotonic() < deadline:
                    ports = subprocess.run(["docker", "port", container, f"{PORT}/tcp"], capture_output=True, text=True)
                    port = ports.stdout.strip()
                    if port:
                        break
                    sleep(0.1)
                else:
                    raise RuntimeError(f"Linux Web container failed to start; see {output / 'web.log'}")
                origin = "http://" + port
                config["PERSONAL_AGENT_WEB_ORIGINS"] = origin
                process.stdin.write(json.dumps(config).encode())
                process.stdin.close()
                yield origin, process, container
            finally:
                (output / "web" / "stop-web").touch()
                try:
                    process.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    subprocess.run(["docker", "stop", "--time", "3", container], check=True, timeout=15)
                subprocess.run(["docker", "cp", f"{container}:/private/data/.", str(data)], check=True, timeout=180)
    finally:
        subprocess.run(["docker", "rm", "-f", "-v", container], check=True, capture_output=True, timeout=20)


if __name__ == "__main__":
    _serve(sys.argv[1])
