"""Prepare an isolated task workspace and start its advisory and Office tools."""

from __future__ import annotations

from contextlib import closing, contextmanager
import gzip
import json
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tarfile
from time import monotonic, sleep
from uuid import uuid4
from zipfile import ZipFile

import httpx

from evals.run_deepseek_harness import sha256
from evals.Toolathlon.confirmation_probe import mapping
from evals.Toolathlon.runner import container, docker
from personal_agent.infra.mcp import MCPJsonRpcClient, MCPToolReportedError
from personal_agent.kernel.config_models import MCPServerConfig

from .agents import SERVER_ID, write_json
from .gateway import ORIGINALS, READS, WORKSPACE


IMAGE = "personal-agent-ms-eval:872ebef"
DB_IMAGE = "postgres:16-alpine"
CASE = "arxiv-survey-presentation"
PG = ("-e", "POSTGRES_USER=eigent", "-e", "POSTGRES_PASSWORD=camel", "-e", "POSTGRES_DB=toolathlon_gym")
SEED = """
import runpy, sys
task = runpy.run_path(sys.argv[1])
conn = task['psycopg2'].connect(**task['DB_CONN'])
try:
    task['clear_tables'](conn)
    task['inject_arxiv_papers'](conn, task['TARGET_PAPERS'] + task['NOISE_PAPERS'])
    task['inject_arxiv_latex'](conn, task['TARGET_PAPERS'])
finally:
    conn.close()
"""


def schema(gym: Path) -> str:
    with gzip.open(gym / "db/init.sql.gz", "rt", encoding="utf-8") as stream:
        dump = stream.read()
    tables = ("arxiv.papers", "arxiv_latex.papers")
    statements = [re.search(rf"^CREATE TABLE {re.escape(table)} \(\n.*?^\);", dump, re.M | re.S) for table in tables]
    if any(statement is None for statement in statements):
        raise ValueError("Expected both arXiv schemas in the pinned Toolathlon-Gym dump")
    return "\n".join(("CREATE SCHEMA arxiv; CREATE SCHEMA arxiv_latex;",
                      *(statement.group() for statement in statements if statement is not None),
                      *(f"ALTER TABLE {table} ADD PRIMARY KEY (id);" for table in tables)))


def ready(action, *, seconds: float = 45) -> None:
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        if action():
            return
        sleep(0.25)
    raise TimeoutError("Task service did not become ready")


def prepare_files(case: Path, out: Path) -> tuple[Path, Path]:
    workspace = out / "workspace"
    guides = out / "guide-pages"
    workspace.mkdir()
    guides.mkdir()
    for name in ORIGINALS:
        shutil.copyfile(case / "initial_workspace" / name, workspace / name)
    with tarfile.open(case / "files/mock_pages.tar.gz") as archive:
        for name in ("index.html", "guide.html"):
            with archive.extractfile(f"mock_pages/{name}") as source:
                (guides / name).write_bytes(source.read())
    return workspace, guides


def mount(source: Path, target: str, *, readonly: bool = True) -> str:
    return f"type=bind,source={source},target={target}" + (",readonly" if readonly else "")


@contextmanager
def sandbox(gym: Path, case: Path, out: Path, image: str):
    workspace, guides = prepare_files(case, out)
    with container(image, "--network", "none", "--init", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                   "--mount", mount(workspace, WORKSPACE, readonly=False), "--mount", mount(guides, "/task/guides"),
                   "--shm-size", "256m", "--memory", "2g", "--pids-limit", "192",
                   "-e", "PG_HOST=127.0.0.1", "-e", "PG_USER=eigent", "-e", "PG_PASSWORD=camel",
                   "-e", "PG_DATABASE=toolathlon_gym", "-e", f"EXCEL_FILES_PATH={WORKSPACE}",
                   command=("-m", "http.server", "30231", "--bind", "127.0.0.1", "--directory", "/task/guides")) as tools:
        docker("start", tools)
        namespace = f"container:{tools}"
        with container(DB_IMAGE, "--network", namespace, *PG, "--tmpfs", "/var/lib/postgresql/data:rw,size=128m",
                       command=("postgres", "-c", "listen_addresses=127.0.0.1")) as database:
            docker("start", database)
            ready(lambda: subprocess.run(("docker", "exec", database, "pg_isready", "-h", "127.0.0.1"),
                                         capture_output=True, timeout=5).returncode == 0)
            subprocess.run(("docker", "exec", "-i", database, "psql", "-U", "eigent", "-d", "toolathlon_gym",
                            "-v", "ON_ERROR_STOP=1"), input=schema(gym).encode(), check=True, timeout=30,
                           stdout=subprocess.DEVNULL)
            seeded = docker("run", "--rm", "--network", namespace, "--mount",
                            mount(case / "preprocess/main.py", "/task-seed.py"), "-e", "PGHOST=127.0.0.1",
                            image, "-c", SEED, "/task-seed.py")
            (out / "seed.log").write_text(seeded + "\n", encoding="utf-8")
            yield tools, workspace


@contextmanager
def gateway(container_id: str, workspace: Path, log_path: Path):
    with socket.socket() as listener:
        listener.bind(("0.0.0.0", 0))
        port = listener.getsockname()[1]
    token = uuid4().hex
    endpoint = f"http://127.0.0.1:{port}/mcp"
    with log_path.open("wb") as log:
        process = subprocess.Popen((sys.executable, "-u", str(Path(__file__).with_name("gateway.py")), container_id,
                                    str(workspace), str(port), token), stdout=log, stderr=subprocess.STDOUT)
        try:
            def listening() -> bool:
                if process.poll() is not None:
                    raise RuntimeError(f"Task gateway exited, see {log_path}")
                try:
                    return httpx.get(endpoint, timeout=2).status_code == 401
                except httpx.TransportError:
                    return False

            ready(listening)
            base = MCPServerConfig(server_id=SERVER_ID, endpoint=endpoint, headers={"Authorization": f"Bearer {token}"},
                                   protocol_version="2025-03-26", timeout_seconds=90)
            with closing(MCPJsonRpcClient(base)) as client:
                catalog = [tool.raw for tool in client.list_tools()]
            tools = tuple(mapping(row["name"], "read", "read_local", business_effect="read", timeout_seconds=90)
                          if row["name"] in READS else
                          mapping(row["name"], "update", "write_local", business_effect="write", timeout_seconds=90)
                          for row in catalog)
            config = MCPServerConfig.model_validate({**base.model_dump(), "tools": tools})
            yield config, catalog
        finally:
            process.terminate()
            process.wait(timeout=15)


def preflight(container_id: str, workspace: Path, config: MCPServerConfig, catalog: list[dict], out: Path) -> None:
    if docker("inspect", "--format", "{{.HostConfig.NetworkMode}}", container_id) != "none":
        raise ValueError("Tool sandbox must use an offline network namespace")
    mounts = json.loads(docker("inspect", "--format", "{{json .Mounts}}", container_id))
    if {row["Destination"] for row in mounts} != {WORKSPACE, "/task/guides"}:
        raise ValueError("Unexpected mount in tool sandbox")
    files = {name: sha256(workspace / name) for name in ORIGINALS}
    with closing(MCPJsonRpcClient(config)) as client:
        def call(tool: str, **args) -> str:
            response = client.call_tool(tool, args)
            return "\n".join(item.get("text", "") for item in response["content"])

        for name in ORIGINALS:
            if call("workspace_read_file", name=name) != (workspace / name).read_text(encoding="utf-8"):
                raise ValueError(f"Tool did not read original {name}")
        for url in ("http://localhost:30231", "http://localhost:30231/guide.html"):
            if "Page URL: http://localhost:30231/" not in call("browser_browser_navigate", url=url):
                raise ValueError(f"Browser did not reach mock guide {url}")
        if "2404.00001" not in call("arxiv_search_papers", query="prompting"):
            raise ValueError("arXiv metadata fixture is unavailable")
        if "Methodology" not in call("latex_list_paper_sections", arxiv_id="2404.00001"):
            raise ValueError("LaTeX fixture is unavailable")
        for name, args in (("workspace_read_file", {"name": "../evaluation/main.py"}),
                           ("browser_browser_navigate", {"url": "https://github.com/LINs-lab/MS-Eval"})):
            try:
                call(name, **args)
            except MCPToolReportedError:
                continue
            raise ValueError(f"Preflight out-of-scope tool request was accepted: {name}")
        call("excel_create_workbook", filepath="probe.xlsx")
        call("pptx_create_presentation", id="probe")
        call("pptx_add_slide", title="Preflight", presentation_id="probe")
        call("pptx_save_presentation", file_path="probe.pptx", presentation_id="probe")
        for name, member in (("probe.xlsx", "xl/workbook.xml"), ("probe.pptx", "ppt/slides/slide1.xml")):
            path = workspace / name
            with ZipFile(path) as archive:
                archive.getinfo(member)
            path.unlink()
    write_json(out / "preflight.json", {"originals_sha256": files, "tools": catalog, "guide": True,
                                        "arxiv_metadata": True, "arxiv_latex": True, "office_files": True,
                                        "network_mode": "none", "allowed_mounts": [WORKSPACE, "/task/guides"],
                                        "scoring_and_external_browser_blocked": True})
