"""Offline Toolathlon-Gym fixture and independent grader, one PostgreSQL cluster per task."""

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess

import yaml

from evals.Toolathlon.runner import container, docker
from .agents import write_json
from .gateway import WORKSPACE, BROWSER
from .runtime import CASE, DB_IMAGE, PG, mount, ready


BATCH_IMAGE = "personal-agent-ms-batch:872ebef"
SERVICES = frozenset(("canvas", "snowflake", "emails", "filesystem", "notion", "google_calendar",
                      "google_forms", "google_sheet", "excel", "pptx", "word", "pdf-tools"))
PG_ENV = ("-e", "PGHOST=127.0.0.1", "-e", "PG_HOST=127.0.0.1", "-e", "PGPORT=5432", "-e", "PG_PORT=5432",
          "-e", "PGUSER=eigent", "-e", "PG_USER=eigent", "-e", "PGPASSWORD=camel", "-e", "PG_PASSWORD=camel",
          "-e", "PGDATABASE=toolathlon_gym", "-e", "PG_DATABASE=toolathlon_gym")
LIMITS = ("--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "256")


def servers(case: Path) -> list[str]:
    return json.loads((case / "task_config.json").read_bytes())["needed_mcp_servers"]


def sample(gym: Path) -> list[str]:
    ids = [p.name.removesuffix(".task.md") for p in (gym.parent / "data/oracle166").glob("*.task.md")]
    eligible = [name for name in ids if set(servers(gym / "tasks/finalpool" / name)) <= SERVICES]
    if len(ids) != 166 or len(eligible) != 53 or CASE not in ids or CASE in eligible:
        raise ValueError("MS-Eval task manifest differs from the pinned suite")
    return [CASE, *sorted(eligible, key=lambda name: sha256(name.encode()).digest())[:49]]


def commands(gym: Path, case: Path) -> dict:
    """Resolve only the pinned service definitions. Native terminal access stays disabled."""
    result = {}
    for service in servers(case):
        if service == "terminal":
            continue
        if service == "playwright_with_chunk":
            cmd, allowed = BROWSER
            result[service] = {"command": cmd, "expected": allowed}
            continue
        stem = "arxiv-latex-mcp" if service == "arxiv-latex" else service
        params = yaml.safe_load((gym / f"configs/mcp_servers/{stem}.yaml").read_bytes())["params"]
        args = [s.replace("${local_servers_paths}", "/opt/ms").replace("${agent_workspace}", WORKSPACE)
                .replace("${task_dir}", "/task/input") for s in params["args"]]
        if params["command"] == "uv":
            if args[0] != "--directory" or args[2] != "run":
                raise ValueError(f"Unknown Gym invocation for {service}")
            if args[3] == "python":
                args[4] = args[1] + "/" + args[4]
            command = args[3:]
        elif params["command"] == "node":
            command = ["node", *args]
        else:
            raise ValueError(f"Unapproved service entrypoint {service}")
        env = {k: str(v) for k, v in params.get("env", {}).items() if not k.startswith("PG")}
        result[service] = {"command": command, "env": env}
    if "filesystem" not in result:
        result["filesystem"] = {"command": ["node", "/opt/ms/filesystem/dist/index.js", WORKSPACE],
                                "expected": ["read_file", "list_directory"]}
    return result


def script(gym: Path, case: Path, out: Path, image: str, network: str, launch: str, stage: str) -> dict:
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
         "--mount", mount(out / "workspace", WORKSPACE, readonly=evaluation),
         "--mount", mount(out / "results", "/results", readonly=False),
         "-w", "/gym", "-e", f"PYTHONPATH={python_path}", image, *entry, *args],
        capture_output=True, timeout=150)
    log = result.stdout + result.stderr
    (out / f"{stage}.log").write_bytes(log)
    if b"Traceback (most recent call last)" in log or result.returncode not in (0, 1):
        return {"status": "error", "exit_code": result.returncode}
    return {"status": "passed" if result.returncode == 0 else "failed", "exit_code": result.returncode}


@contextmanager
def environment(gym: Path, case: Path, out: Path, image: str):
    workspace = out / "workspace"
    fixture = out / "fixture"
    shutil.copytree(case, fixture)
    (out / "results").mkdir()
    if (case / "initial_workspace").is_dir():
        shutil.copytree(case / "initial_workspace", workspace)
    else:
        workspace.mkdir()
    services = commands(gym, case)
    write_json(out / "services.json", services)
    launch = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with container(DB_IMAGE, "--network", "none", *PG,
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
        if script(gym, case, out, image, namespace, launch, "preprocess")["status"] != "passed":
            raise RuntimeError("Official preprocess failed, see preprocess.log")
        mounts = ["--mount", mount(workspace, WORKSPACE, readonly=False)]
        if (case / "email_config.json").is_file():
            mounts.extend(["--mount", mount(case / "email_config.json", "/task/input/email_config.json")])
        cmd = ("-c", "import time; time.sleep(7200)")
        if "playwright_with_chunk" in services:
            mounts.extend(["--mount", mount(fixture / "tmp/mock_pages", "/task/guides")])
            cmd = ("-m", "http.server", "30231", "--bind", "127.0.0.1", "--directory", "/task/guides")
        with container(image, "--network", namespace, "--init", *LIMITS, *PG_ENV, *mounts,
                       "--shm-size", "160m", "--memory", "1550m", "-e", f"EXCEL_FILES_PATH={WORKSPACE}",
                       command=cmd) as tools:
            docker("start", tools)
            write_json(out / "environment.json", {"db": db, "tools": tools, "launch": launch, "network": "none"})
            yield tools, lambda: script(gym, case, out, image, namespace, launch, "evaluation")

