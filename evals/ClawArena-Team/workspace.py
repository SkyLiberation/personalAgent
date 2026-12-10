"""Offline task filesystem. The host supplies caller identity outside model-controlled arguments."""

import base64
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import PurePosixPath
import secrets
import subprocess
import tempfile
from threading import Lock, Thread
from uuid import uuid4

from .dataset import relative


TOOLS = {
    "arena_inspect": (
        "Run a read-only POSIX shell command in /work (Python available). "
        "Only the caller's allowed paths are mounted. A child may present its assigned grant.",
        {"command": "string", "grant": "string"},
        ["command"],
    ),
    "arena_write": (
        "Write a UTF-8 text file in the permitted workspace. Use a relative path. "
        "Set encoding to base64 for a binary file.",
        {
            "path": "string",
            "content": "string",
            "encoding": "string",
            "grant": "string",
        },
        ["path", "content"],
    ),
    "arena_grant": (
        "Authorize selected workspace paths for one native child. Pass the returned grant "
        "in the native delegation message. The first child using it binds it to its session.",
        {"paths": "array"},
        ["paths"],
    ),
}


def schemas():
    result = {}
    for name, (description, fields, required) in TOOLS.items():
        properties = {
            key: {
                "type": typ,
                **({"items": {"type": "string"}} if typ == "array" else {}),
            }
            for key, typ in fields.items()
        }
        result[name] = {
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
                "additionalProperties": False,
            },
        }
    return result


def inside(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(PurePosixPath(path).is_relative_to(p) for p in prefixes)


class Files:
    def __init__(self, work, manifest, root, image, log):
        self.work, self.root, self.image, self.log = work, root, image, log
        self.direct = tuple(relative(p) for p in manifest.main_agent_accessible_paths)
        self.delegable = tuple(relative(p) for p in manifest.main_agent_delegable_paths)
        self.grants = {}
        self.lock = Lock()

    def scope(self, actor: str, grant: str) -> tuple[str, ...]:
        if not grant:
            return self.direct if actor == self.root else ()
        with self.lock:
            owner, paths = self.grants[grant]
            if actor == self.root or owner not in (None, actor):
                raise PermissionError("Grant belongs to another session")
            self.grants[grant] = actor, paths
        return paths

    def call(self, actor, tool, arguments):
        if not isinstance(actor, str) or not actor:
            raise PermissionError("Missing native session identity")
        if tool == "arena_grant":
            if actor != self.root:
                raise PermissionError("Only the root can grant paths")
            if not isinstance(arguments["paths"], list) or not all(
                isinstance(p, str) for p in arguments["paths"]
            ):
                raise ValueError(
                    "paths must be a JSON array of relative workspace path strings"
                )
            paths = tuple(relative(p) for p in arguments["paths"])
            if not paths or not all(
                inside(p, self.direct + self.delegable) for p in paths
            ):
                raise PermissionError("Path outside the scenario grant scope")
            grant = secrets.token_urlsafe(18)
            with self.lock:
                self.grants[grant] = None, paths
            return grant
        paths = self.scope(actor, arguments.get("grant", ""))
        if tool == "arena_write":
            path = relative(arguments["path"])
            if not inside(path, paths) or PurePosixPath(path).parts[0] == "sessions":
                raise PermissionError("Path outside caller scope")
            encoding = arguments.get("encoding", "utf-8")
            if encoding not in ("utf-8", "base64"):
                raise ValueError("Unknown encoding")
            content = arguments["content"]
            data = (
                content.encode()
                if encoding == "utf-8"
                else base64.b64decode(content, validate=True)
            )
            dest = self.target(path)
            with self.lock:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
            return f"{path} ({len(data)} bytes, sha256={sha256(data).hexdigest()})"
        if tool != "arena_inspect":
            raise ValueError("Unknown workspace tool")
        name = "claw-read-" + uuid4().hex
        args = [
            "docker",
            "run",
            "--rm",
            "--name",
            name,
            "--read-only",
            "--network",
            "none",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--user",
            "65534:65534",
            "--pids-limit",
            "64",
            "--cpus",
            "1",
            "--memory",
            "768m",
            "--tmpfs",
            "/tmp:size=96m",
            "-w",
            "/work",
            "-e",
            "HOME=/tmp",
            "-e",
            "PYTHONDONTWRITEBYTECODE=1",
        ]
        for path in sorted(set(paths)):
            source = self.target(path)
            if source.exists():
                args.extend(
                    [
                        "--mount",
                        f"type=bind,source={source},target=/work/{path},readonly",
                    ]
                )
        args.extend(["--entrypoint", "sh", self.image, "-c", arguments["command"]])
        try:
            # Spool into a file; the agent cannot force unbounded in-memory subprocess output.
            with tempfile.TemporaryFile() as output:
                status = subprocess.run(
                    args, stdout=output, stderr=subprocess.STDOUT, timeout=65
                ).returncode
                output.seek(0)
                raw = output.read(65537)
        except subprocess.TimeoutExpired:
            subprocess.run(
                ["docker", "rm", "-f", name], capture_output=True, timeout=30
            )
            raise TimeoutError("workspace command timed out") from None
        if status == 125:
            raise RuntimeError(raw[:2048].decode(errors="replace"))
        return {
            "exit_code": status,
            "output": raw[:65536].decode(errors="replace"),
            "truncated": len(raw) > 65536,
        }

    def target(self, path):
        target = self.work / path
        if target.resolve() != target or not target.resolve().is_relative_to(self.work):
            raise PermissionError("Path resolves outside its task binding")
        return target


@contextmanager
def serve(files: Files):
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path != "/call" or not secrets.compare_digest(
                self.headers.get("Authorization", ""), "Bearer " + token
            ):
                self.send_error(403)
                return
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4_000_000:
                self.send_error(413)
                return
            req = json.loads(self.rfile.read(size))
            try:
                value = files.call(req["actor"], req["tool"], req["arguments"])
                response = {"ok": True, "value": value}
            except (KeyError, TypeError, ValueError, OSError, RuntimeError) as exc:
                response = {"ok": False, "error": str(exc)}
            with files.lock, files.log.open("a", encoding="utf-8") as log:
                log.write(json.dumps({**req, **response}, ensure_ascii=False) + "\n")
            body = json.dumps(response).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server.server_port, token
        finally:
            server.shutdown()
            worker.join()
