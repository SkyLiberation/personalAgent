"""Observe the official plugin's platform receipts without writing benchmark facts."""

from __future__ import annotations

import json
import secrets
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from time import monotonic, sleep
from typing import Iterator
from urllib.parse import quote

import httpx
from pydantic import BaseModel, Field

PING = "/v1/ping/"
ADD = "/v3/memories/add/"
SEARCH = "/v3/memories/search/"


class Receipt(BaseModel):
    event_id: str = Field(min_length=1)


@dataclass
class Operation:
    turn: str
    endpoint: str
    status: int
    digest: str
    event_id: str | None = None
    processed: str | None = None
    transport_error: str | None = None


class MemoryTraffic:
    """One loopback listener per SDK host. Only the parent holds the platform credential."""

    def __init__(self, key: str, user: str, directory: Path, capture: bool):
        self.user = user
        self.capture = capture
        self.offline = not key
        self.token = secrets.token_hex(24)
        self.journal = directory / "mem0.jsonl"
        self.turn = "startup"
        self.pings: Queue[int] = Queue()
        self.failure: str | None = None
        self.writes: Queue[Operation] = Queue()
        self.client = httpx.Client(
            base_url="https://api.mem0.ai",
            timeout=45,
            headers={
                "Authorization": f"Token {key}",
                "Content-Type": "application/json",
            },
        )

    def record(self, operation: Operation) -> None:
        with self.journal.open("a", encoding="utf-8") as handle:
            print(json.dumps(asdict(operation)), file=handle)

    def read(self, method: str, path: str, body: bytes = b"") -> httpx.Response:
        # POST search is read-only. Never replay a possibly committed ADD.
        if (method, path) not in {("GET", PING), ("POST", SEARCH)} and not (
            method == "GET" and path.startswith("/v1/event/")
        ):
            raise ValueError("unexpected read endpoint")
        attempt = 0
        while True:
            try:
                return self.client.request(method, path, content=body)
            except httpx.TransportError as error:
                self.record(
                    Operation(
                        self.turn,
                        path,
                        0,
                        sha256(body).hexdigest(),
                        transport_error=type(error).__name__,
                    )
                )
                if attempt == 2:
                    raise
                sleep(2**attempt)
                attempt += 1

    def forward(self, method: str, path: str, body: bytes) -> tuple[int, bytes]:
        if self.offline:
            return 503, b'{"error":"offline configuration check"}'
        if (method, path) not in {("GET", PING), ("POST", ADD), ("POST", SEARCH)}:
            return 403, b"{}"
        if path != PING:
            payload = json.loads(body)
            scope = payload.get("filters") if path == SEARCH else payload
            if not isinstance(scope, dict) or scope.get("user_id") != self.user:
                raise ValueError("unexpected Mem0 user")
            if path == ADD and not self.capture:
                return 403, b"{}"
        op = Operation(self.turn, path, 0, sha256(body).hexdigest())
        try:
            response = (
                self.client.post(ADD, content=body)
                if path == ADD
                else self.read(method, path, body)
            )
            op.status = response.status_code
            if (
                path == PING
                and response.is_success
                and response.json().get("status") != "ok"
            ):
                raise ValueError("Mem0 authentication failed")
            if path == ADD and response.is_success:
                op.event_id = Receipt.model_validate_json(response.content).event_id
            return op.status, response.content
        finally:
            self.record(op)
            if path == ADD:
                self.writes.put(op)

    def check_traffic(self) -> None:
        if self.failure:
            raise RuntimeError(self.failure)

    def wait_ping(self) -> None:
        try:
            status = self.pings.get(timeout=60)
        except Empty as error:
            raise TimeoutError("未观察到 Mem0 SDK 初始化请求") from error
        self.check_traffic()
        if self.offline and status != 503:
            raise RuntimeError("离线检查意外连接到平台")

    def wait_capture(self) -> None:
        try:
            op = self.writes.get(timeout=90)
        except Empty as error:
            raise TimeoutError("未观察到 Mem0 自动写入回执") from error
        if not op.event_id:
            raise RuntimeError(f"Mem0 写入缺少事件 ID，HTTP {op.status}")
        deadline = monotonic() + 120
        while monotonic() < deadline:
            result = self.read("GET", f"/v1/event/{quote(op.event_id, safe='')}/")
            result.raise_for_status()
            op.processed = result.json()["status"]
            if op.processed == "SUCCEEDED":
                self.record(op)
                return
            if op.processed == "FAILED":
                self.record(op)
                raise RuntimeError("Mem0 写入事件失败")
            sleep(1)
        raise TimeoutError("Mem0 写入未在 120 秒内完成")

    @contextmanager
    def listen(self) -> Iterator[str]:
        traffic = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                # Never echo headers, provider error bodies or the request URL.
                return

            def serve(self) -> None:
                if self.headers.get("Authorization") != f"Token {traffic.token}":
                    self.send_error(403)
                    return
                try:
                    body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                    status, content = traffic.forward(self.command, self.path, body)
                except (httpx.HTTPError, ValueError, KeyError, AttributeError):
                    status, content = 502, b'{"error":"invalid memory exchange"}'
                if not traffic.offline and not 200 <= status < 300:
                    traffic.failure = (
                        f"Mem0 请求失败，阶段 {traffic.turn}，HTTP {status}"
                    )
                if self.path == PING:
                    traffic.pings.put(status)
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            do_GET = do_POST = serve

        with self.client, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.daemon_threads = False
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                yield f"http://127.0.0.1:{server.server_port}"
            finally:
                server.shutdown()
                thread.join()
