"""Offline Toolathlon-Gym fixture and independent grader, one PostgreSQL cluster per task."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess

import yaml

from evals.Toolathlon.runner import container, docker
from .agents import write_json
from .gateway import PLAYWRIGHT_TOOLS, WORKSPACE
from .runtime import CASE, DB_IMAGE, PG, mount, ready


BATCH_IMAGE = "personal-agent-ms-batch:872ebef"
FRESH_IMAGE = "personal-agent-ms-fresh:872ebef"
REMAINING_IMAGE = "personal-agent-ms-remaining:872ebef"
SERVICES = frozenset(("canvas", "snowflake", "emails", "filesystem", "notion", "google_calendar",
                      "google_forms", "google_sheet", "excel", "pptx", "word", "pdf-tools"))
PG_ENV = ("-e", "PGHOST=127.0.0.1", "-e", "PG_HOST=127.0.0.1", "-e", "PGPORT=5432", "-e", "PG_PORT=5432",
          "-e", "PGUSER=eigent", "-e", "PG_USER=eigent", "-e", "PGPASSWORD=camel", "-e", "PG_PASSWORD=camel",
          "-e", "PGDATABASE=toolathlon_gym", "-e", "PG_DATABASE=toolathlon_gym")
LIMITS = ("--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "256")


def servers(case: Path) -> list[str]:
    return json.loads((case / "task_config.json").read_bytes())["needed_mcp_servers"]


def sample(gym: Path, cohort: str = "original") -> list[str]:
    ids = [p.name.removesuffix(".task.md") for p in (gym.parent / "data/oracle166").glob("*.task.md")]
    eligible = [name for name in ids if set(servers(gym / "tasks/finalpool" / name)) <= SERVICES]
    if len(ids) != 166 or len(eligible) != 53 or CASE not in ids or CASE in eligible:
        raise ValueError("MS-Eval task manifest differs from the pinned suite")
    ordered = sorted(ids, key=lambda name: sha256(name.encode()).digest())
    original = [CASE, *[name for name in ordered if name in eligible][:49]]
    if cohort == "original":
        return original
    fresh = [name for name in ordered if name not in original
             and "terminal" not in servers(gym / "tasks/finalpool" / name)]
    if cohort not in ("fresh", "remaining") or len(fresh) != 52:
        raise ValueError("Unknown cohort or changed MS-Eval eligibility")
    if cohort == "fresh":
        return fresh[:50]
    return fresh[50:] + [name for name in ordered if name not in original and name not in fresh]


SERVICE_FILES = {"fetch": "npx-fetch", "arxiv-latex": "arxiv-latex-mcp", "rail_12306": "12306",
                 "scholarly": "scholarly_search", "youtube-transcript": "youtube_transcript"}


def expand(value: str) -> str:
    return (value.replace("${local_servers_paths}", "/opt/ms").replace("${agent_workspace}", WORKSPACE)
            .replace("${task_dir}", "/task/input"))


def commands(gym: Path, case: Path, cohort: str, *, native: bool) -> dict:
    """Bind only declared Gym services. The first two cohorts excluded the terminal."""
    result = {}
    for service in servers(case):
        if service == "terminal" and cohort != "remaining":
            continue
        stem = SERVICE_FILES.get(service, service)
        config = yaml.safe_load((gym / f"configs/mcp_servers/{stem}.yaml").read_bytes())
        params = config["params"]
        args = [expand(s) for s in params["args"]]
        if service == "yahoo-finance":
            command = ["python", expand(params["cwd"]) + "/" + args[1]]
        elif service == "youtube-transcript":
            command = ["python", *args]
        elif params["command"] == "uv":
            if args[0] != "--directory" or args[2] != "run":
                raise ValueError(f"Unknown Gym invocation for {service}")
            if args[3] == "python":
                args[4] = args[1] + "/" + args[4]
            command = args[3:]
        elif params["command"] == "node":
            command = ["node", *args]
        else:
            raise ValueError(f"Unapproved service entrypoint {service}")
        env = {k: expand(str(v)) for k, v in params.get("env", {}).items() if not k.startswith("PG")}
        result[service] = {"command": command, "env": env}
        if service in {"playwright_with_chunk", "fetch"}:
            prompt = (case / "docs/task.md").read_text("utf-8")
            port, = set(re.findall(r"http://localhost:(\d{1,5})\b", prompt))
            result[service]["port"] = port
            if service == "playwright_with_chunk":
                command.extend([
                    "--no-sandbox", "--executable-path",
                    "/root/.cache/ms-playwright/chromium-1182/chrome-linux/chrome",
                    "--allowed-origins", f"localhost:{port}",
                ])
                result[service].update(
                    expected=PLAYWRIGHT_TOOLS, cwd=expand(params["cwd"]),
                    client_session_timeout_seconds=config["client_session_timeout_seconds"],
                )
    if "filesystem" not in result:
        expected = ["read_file", "list_directory"]
        if native:
            expected.extend(["write_file", "edit_file"])
        result["filesystem"] = {"command": ["node", "/opt/ms/filesystem/dist/index.js", WORKSPACE],
                                "expected": expected}
    return result


@dataclass(frozen=True)
class TaskWorkspace:
    volume: str

    @property
    def mount(self) -> str:
        return f"type=volume,source={self.volume},target={WORKSPACE},volume-subpath={Path(WORKSPACE).name}"


@contextmanager
def task_workspace(image: str, out: Path, *, native_image: str | None):
    """The Linux Web host mounts the parent. Expose only the task directory to other containers."""
    workspace = TaskWorkspace(docker("volume", "create"))
    seed = f"/volume/{Path(WORKSPACE).name}"
    try:
        # MCP writers run as uid 0, both native agents as uid 65534. Default ACLs also
        # cover new files created after seeding, without granting access to other users.
        permissions = (
            'chmod -R u+rwX,go-rwx "$1"; '
            'setfacl -RP -m u:65534:rwX,d:u:65534:rwx,d:u:0:rwx,d:g::---,d:o::--- "$1"'
            if native_image else 'chmod -R a+rwX "$1"'
        )
        docker("run", "--rm", "--network", "none", "--read-only", "--user", "0:0", *LIMITS,
               "--mount", mount(out / "workspace", "/seed"),
               "--mount", f"type=volume,source={workspace.volume},target=/volume",
               "--entrypoint", "sh", native_image or image, "-ec",
               'mkdir "$1"; cp -R --preserve=mode,timestamps /seed/. "$1/"; ' + permissions, "seed", seed)
        try:
            yield workspace
        finally:
            with (out / "workspace.tar").open("xb") as archive:
                subprocess.run(["docker", "run", "--rm", "--network", "none", *LIMITS, "--read-only",
                                "--cap-add", "DAC_OVERRIDE", "--mount", workspace.mount + ",readonly", "--entrypoint", "tar", image,
                                "-C", WORKSPACE, "-cf", "-", "."], stdout=archive, check=True, timeout=150)
    finally:
        docker("volume", "rm", workspace.volume)


def script(gym: Path, case: Path, out: Path, image: str, network: str, launch: str, stage: str,
           workspace_mount: str) -> dict:
    relative = f"tasks/finalpool/{case.name}"
    evaluation = stage == "evaluation"
    entry = [f"{relative}/{stage}/main.py"]
    python_path = "/gym"
    args = ["--agent_workspace", WORKSPACE, "--launch_time", launch]
    if evaluation:
        # Some upstream graders import sibling checks with relative imports.
        entry = ["-m", f"tasks.finalpool.{case.name}.evaluation.main"]
        python_path += f":/gym/{relative}/evaluation"
        args.extend(["--groundtruth_workspace", f"/gym/{relative}/groundtruth_workspace",
                     "--res_log_file", "/results/result.json"])
    result = subprocess.run(
        ["docker", "run", "--rm", "--network", network, *LIMITS, *PG_ENV,
         "--mount", mount(gym / "utils", "/gym/utils"),
         "--mount", mount(out / "fixture", f"/gym/{relative}", readonly=evaluation),
         "--mount", workspace_mount + (",readonly" if evaluation else ""),
         "--mount", mount(out / "results", "/results", readonly=False),
         "-w", "/gym", "-e", f"PYTHONPATH={python_path}", image, *entry, *args],
        capture_output=True, timeout=150)
    log = result.stdout + result.stderr
    (out / f"{stage}.log").write_bytes(log)
    if b"Traceback (most recent call last)" in log or result.returncode not in (0, 1):
        return {"status": "error", "exit_code": result.returncode}
    return {"status": "passed" if result.returncode == 0 else "failed", "exit_code": result.returncode}


def start_woocommerce(tools: str) -> None:
    """Gym's WooCommerce MCP uses its separate PostgreSQL-backed REST service."""
    docker("exec", "-d", tools, "node", "/opt/ms/woocommerce-mcp/dist/services/pg-rest-server.js")
    probe = ("import json, urllib.request; "
             "url = 'http://127.0.0.1:8081/wp-json/wc/v3/products?per_page=1'; "
             "data = json.load(urllib.request.urlopen(url, timeout=3)); "
             "raise SystemExit(not isinstance(data, list))")
    ready(lambda: subprocess.run(["docker", "exec", tools, "python", "-c", probe],
                                 capture_output=True, timeout=10).returncode == 0)


@contextmanager
def environment(gym: Path, case: Path, out: Path, image: str, cohort: str, *, native_image: str | None):
    workspace = out / "workspace"
    fixture = out / "fixture"
    shutil.copytree(case, fixture)
    (out / "results").mkdir()
    if (case / "initial_workspace").is_dir():
        shutil.copytree(case / "initial_workspace", workspace)
    else:
        workspace.mkdir()
    services = commands(gym, case, cohort, native=native_image is not None)
    if "memory" in services:
        (workspace / "memory").mkdir(exist_ok=True)
    launch = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with ExitStack() as resources, container(DB_IMAGE, "--network", "none", *PG,
                   "--mount", mount(gym / "db/init.sql.gz", "/seed.sql.gz"),
                   "--tmpfs", "/var/lib/postgresql/data:rw,size=480m",
                   command=("postgres", "-c", "listen_addresses=127.0.0.1", "-c", "shared_buffers=32MB",
                            "-c", "fsync=off", "-c", "max_wal_size=128MB")) as db:
        docker("start", db)
        ready(lambda: subprocess.run(["docker", "exec", db, "pg_isready", "-h", "127.0.0.1", "-U", "eigent"],
                                     capture_output=True, timeout=10).returncode == 0)
        if docker("inspect", "--format", "{{.HostConfig.NetworkMode}}", db) != "none":
            raise ValueError("Database must have no external network")
        with (out / "seed.log").open("wb") as log:
            subprocess.run(["docker", "exec", db, "sh", "-ec",
                            "gzip -dc /seed.sql.gz | psql -q -U eigent -d toolathlon_gym -v ON_ERROR_STOP=1"],
                           stdout=log, stderr=subprocess.STDOUT, check=True, timeout=150)
        namespace = f"container:{db}"
        work_mount = mount(workspace, WORKSPACE, readonly=False)
        if script(gym, case, out, image, namespace, launch, "preprocess", work_mount)["status"] != "passed":
            raise RuntimeError("Official preprocess failed, see preprocess.log")
        shared = None
        if native_image or "terminal" in services:
            shared = resources.enter_context(task_workspace(image, out, native_image=native_image))
            work_mount = shared.mount
        mounts = ["--mount", work_mount]
        if (case / "email_config.json").is_file():
            mounts.extend(["--mount", mount(case / "email_config.json", "/task/input/email_config.json")])
        cmd = ("-c", "import time; time.sleep(7200)")
        site = services.get("playwright_with_chunk") or services.get("fetch")
        if site:
            pages = next(p for p in (fixture / "tmp/mock_pages", fixture / "files/mock_pages")
                         if p.is_dir() and any(p.iterdir()))
            mounts.extend(["--mount", mount(pages, "/task/guides")])
            port = site["port"]
            cmd = ("-m", "http.server", port, "--bind", "127.0.0.1", "--directory", "/task/guides")
        with ExitStack() as stack, container(image, "--network", namespace, "--init", *LIMITS, *PG_ENV, *mounts,
                       "--shm-size", "160m", "--memory", "1550m", "-e", f"EXCEL_FILES_PATH={WORKSPACE}",
                       command=cmd) as tools:
            docker("start", tools)
            if "woocommerce" in services:
                start_woocommerce(tools)
            if "terminal" in services:
                terminal = stack.enter_context(container(
                    image, "--network", "none", "--init", *LIMITS, "--read-only", "--user", "65534:65534",
                    "--memory", "1024m", "--cpus", "1", "--tmpfs", "/tmp:rw,size=192m", "-e", "HOME=/tmp",
                    "--mount", work_mount, "-w", WORKSPACE,
                    command=("-c", "import time; time.sleep(7200)")))
                docker("start", terminal)
                services["terminal"]["container"] = terminal
            write_json(out / "services.json", services)
            write_json(out / "environment.json", {"db": db, "tools": tools, "launch": launch, "network": "none"})
            yield tools, shared, lambda: script(gym, case, out, image, namespace, launch, "evaluation", work_mount)

