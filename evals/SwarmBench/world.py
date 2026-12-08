"""Load one pinned Batch Download instance and expose its official helper tools."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from threading import Thread
from urllib.error import HTTPError
from urllib.request import urlopen
from zipfile import ZipFile

REVISION = "a90eea402810e46291f004843ae3013346290c3f"
URL = "https://github.com/ying1973/SwarmBench.git"


def instance_ids(source: Path) -> list[str]:
    if not source.exists():
        subprocess.run(
            ["git", "clone", "--bare", "--filter=blob:none", URL, str(source)],
            check=True,
        )
    catalog = subprocess.check_output(
        [
            "git",
            "-C",
            str(source),
            "show",
            REVISION + ":swarm-bench/data/batch-download/tasks/task.jsonl",
        ]
    )
    ids = [json.loads(line)["task_id"] for line in catalog.splitlines()]
    if (
        not ids
        or len(set(ids)) != len(ids)
        or any(
            not isinstance(key, str)
            or not key
            or Path(key).name != key
            or key in {".", ".."}
            for key in ids
        )
    ):
        raise ValueError("Invalid upstream Batch Download catalog")
    return ids


def load_snapshot(source: Path, instance: str, out: Path) -> Path:
    if instance not in instance_ids(source):
        raise ValueError(f"Unknown upstream Batch Download instance: {instance!r}")
    paths = [
        "benchmark/schemas",
        "benchmark/tools/base_tool.py",
        "benchmark/tasks/batch_download",
    ]
    paths += [
        "data/batch-download/" + name
        for name in ("python", "gold_v2", "tasks", f"universe/{instance}")
    ]
    archive = out / "snapshot.zip"
    with archive.open("wb") as target:
        subprocess.run(
            [
                "git",
                "-C",
                str(source),
                "-c",
                "core.protectNTFS=false",
                "-c",
                "core.autocrlf=false",
                "archive",
                "--format=zip",
                REVISION + ":swarm-bench",
                *paths,
            ],
            stdout=target,
            check=True,
        )
    upstream = (out / "upstream").resolve()
    if os.name == "nt":
        # Keep the extended path for both extraction and the official dataset reader.
        path = str(upstream)
        if not path.startswith("\\\\?\\"):
            upstream = Path(
                "\\\\?\\UNC\\" + path[2:]
                if path.startswith("\\\\")
                else "\\\\?\\" + path
            )
    with ZipFile(archive) as packed:
        packed.extractall(upstream)
    return upstream


@contextmanager
def serving(server):
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@contextmanager
def episode(source: Path, instance: str, out: Path, *, bridge_token: str | None = None):
    sys.path.insert(0, str(load_snapshot(source, instance, out)))
    from benchmark.tasks.batch_download.dataset import (
        BATCH_DOWNLOAD_ROOT,
        BatchDownloadDatasetAdapter,
    )
    from benchmark.tasks.batch_download.evaluator import BatchDownloadEvaluator
    from batch_download_env.service import build_server
    from batch_download_env.service import BatchDownloadServiceHandler
    from batch_download_env.tools import build_batch_download_tools

    dataset = BatchDownloadDatasetAdapter()
    task = dataset.get(instance)
    backend = build_server(
        host="127.0.0.1",
        port=0,
        root=BATCH_DOWNLOAD_ROOT,
        workspace_root=out / "downloads",
    )
    backend.universe.prepare_workspace(instance)
    grader = BatchDownloadEvaluator(dataset)
    grader.universe = backend.universe
    private_prefix = ""
    if bridge_token is not None:
        private_prefix = "/" + secrets.token_urlsafe(32)

        class PrivateBackend(BatchDownloadServiceHandler):
            def parse_request(self):
                if not super().parse_request():
                    return False
                prefix, separator, route = self.path[1:].partition("/")
                if not separator or not secrets.compare_digest(
                    prefix.encode(), private_prefix[1:].encode()
                ):
                    self.send_error(403)
                    return False
                self.path = "/" + route
                return True

        backend.RequestHandlerClass = PrivateBackend
    with serving(backend) as endpoint:
        if bridge_token is not None:
            try:
                with urlopen(endpoint + "/health", timeout=5):
                    raise RuntimeError(
                        "Upstream environment accepted an unscoped request"
                    )
            except HTTPError as exc:
                if exc.code != 403:
                    raise
        tools = {
            tool.name: tool
            for tool in build_batch_download_tools(
                task_id=instance, base_url=endpoint + private_prefix
            )
        }

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                if bridge_token is not None and not secrets.compare_digest(
                    self.headers.get("Authorization", "").encode(),
                    f"Bearer {bridge_token}".encode(),
                ):
                    self.send_error(403)
                    return
                try:
                    tool = tools[self.path.removeprefix("/")]
                    args = json.loads(
                        self.rfile.read(int(self.headers["Content-Length"]))
                    )
                    result = asyncio.run(tool.run_with_retry(args))
                    payload = json.dumps(asdict(result), ensure_ascii=False).encode()
                except Exception as exc:
                    self.send_error(400, type(exc).__name__)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format, *args):
                pass

        with serving(ThreadingHTTPServer(("127.0.0.1", 0), Handler)) as helper_url:
            yield (
                task.prompt,
                [t.schema()["function"] for t in tools.values()],
                helper_url,
                grader,
            )
