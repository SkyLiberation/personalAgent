"""The stdio and Streamable HTTP transports for a single MCP session."""

from __future__ import annotations

import http.client
import io
import json
import math
import os
import queue
import re
import socket
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial
from typing import Any, Literal
from urllib.parse import urlsplit

from personal_agent.kernel.config_models import MCPServerConfig

ErrorKind = Literal["configuration", "authorization", "disconnected", "timeout", "protocol", "rpc", "transient"]
MessageHandler = Callable[[dict[str, Any]], None]
FailureHandler = Callable[["MCPError"], None]
WireMessage = dict[str, Any]


class MCPError(RuntimeError):
    def __init__(self, message: str, *, kind: ErrorKind = "protocol", not_sent: bool = False) -> None:
        super().__init__(message)
        self.kind = kind
        self.not_sent = not_sent


_PARENT_ENV = frozenset({
    "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "TMPDIR",
    "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA",
    "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432",
    "LANG", "LC_ALL", "LC_CTYPE",
})
_ENV_REFERENCE = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")
_CLOSE_TIMEOUT = 5.0


def credential_environment(config: MCPServerConfig) -> tuple[str, ...]:
    values = (*config.env.values(), *config.headers.values(), config.authorization or "")
    return tuple(sorted({match.group(1) or match.group(2) for value in values for match in _ENV_REFERENCE.finditer(value)}))


def _resolve_value(value: str, secrets: set[str]) -> str:
    def replace(match: re.Match[str]) -> str:
        resolved = os.getenv(match.group(1) or match.group(2))
        if not resolved:
            raise MCPError("An MCP credential reference is unavailable.", kind="authorization", not_sent=True)
        secrets.add(resolved)
        return resolved

    return _ENV_REFERENCE.sub(replace, value)


def _json_message(text: str | bytes) -> WireMessage:
    def invalid_number(value: str) -> None:
        raise ValueError(value)

    def unique_keys(pairs: list[tuple[str, Any]]) -> WireMessage:
        obj: WireMessage = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(key)
            obj[key] = value
        return obj

    def finite_number(value: str) -> float:
        result = float(value)
        if not math.isfinite(result):
            raise ValueError(value)
        return result

    try:
        message = json.loads(text, parse_constant=invalid_number, parse_float=finite_number, object_pairs_hook=unique_keys)
    except (ValueError, UnicodeError, RecursionError):
        raise MCPError("MCP returned an invalid JSON-RPC message.") from None
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        raise MCPError("MCP returned an invalid JSON-RPC envelope.")
    return message


class StdioTransport:
    def __init__(self, config: MCPServerConfig, on_message: MessageHandler, on_failure: FailureHandler) -> None:
        self._config = config
        self._on_message = on_message
        self._on_failure = on_failure
        self._write_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._pending: dict[int, queue.Queue[WireMessage | MCPError]] = {}
        self._closed = False
        self._process: subprocess.Popen[str] | None = None
        self._reader: threading.Thread | None = None
        self._stderr: threading.Thread | None = None
        self.secrets: set[str] = set()

    def start(self) -> None:
        with self._state_lock:
            if self._closed:
                raise MCPError("MCP stdio is closed.", kind="disconnected", not_sent=True)
            env = {key: value for key, value in os.environ.items() if key.upper() in _PARENT_ENV}
            for key, value in self._config.env.items():
                resolved = _resolve_value(value, self.secrets)
                env[key] = resolved
                if re.search(r"token|secret|password|api.?key|authorization|credential|cookie", key, re.I):
                    self.secrets.add(resolved)
            startupinfo = None
            if os.name == "nt":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            try:
                self._process = subprocess.Popen(
                    [self._config.command or "", *self._config.args], env=env, startupinfo=startupinfo,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", bufsize=1,
                )
            except (OSError, ValueError):
                raise MCPError("MCP stdio process could not start.", kind="configuration", not_sent=True) from None
            self._reader = threading.Thread(target=self._read_stdout, daemon=True)
            self._stderr = threading.Thread(target=self._discard_stderr, daemon=True)
            self._reader.start()
            self._stderr.start()

    def request(self, payload: WireMessage, timeout: float) -> WireMessage:
        request_id = payload.get("id")
        inbox: queue.Queue[WireMessage | MCPError] = queue.Queue()
        try:
            with self._write_lock:
                with self._state_lock:
                    process = self._process
                    if self._closed or process is None or process.poll() is not None or process.stdin is None:
                        raise MCPError("MCP stdio is disconnected.", kind="disconnected", not_sent=True)
                    if request_id is not None:
                        self._pending[request_id] = inbox
                try:
                    process.stdin.write(json.dumps(payload, allow_nan=False) + "\n")
                    process.stdin.flush()
                except (OSError, ValueError):
                    raise MCPError("MCP stdio write interrupted.", kind="disconnected") from None
            if request_id is None:
                return {}
            try:
                response = inbox.get(timeout=timeout)
            except queue.Empty:
                raise MCPError("MCP stdio response timed out.", kind="timeout") from None
            if isinstance(response, MCPError):
                raise response
            return response
        finally:
            if request_id is not None:
                with self._state_lock:
                    self._pending.pop(request_id, None)

    def _read_stdout(self) -> None:
        process = self._process
        assert process is not None and process.stdout is not None
        error = MCPError("MCP stdio connection ended.", kind="disconnected")
        try:
            with process.stdout as stream:
                for line in stream:
                    if not line.strip():
                        continue
                    message = _json_message(line)
                    if "method" in message:
                        self._on_message(message)
                        continue
                    request_id = message.get("id")
                    with self._state_lock:
                        inbox = self._pending.get(request_id) if type(request_id) is int else None
                        if inbox is not None:
                            inbox.put_nowait(message)
        except (MCPError, OSError, UnicodeError):
            pass
        finally:
            self._fail_pending(error)
            self._on_failure(error)

    def _discard_stderr(self) -> None:
        process = self._process
        assert process is not None and process.stderr is not None
        try:
            with process.stderr as stream:
                for _ in stream:
                    pass
        except (OSError, UnicodeError):
            pass

    def _fail_pending(self, error: MCPError) -> None:
        with self._state_lock:
            for inbox in self._pending.values():
                inbox.put_nowait(error)

    def close(self) -> bool:
        deadline = time.monotonic() + _CLOSE_TIMEOUT
        with self._state_lock:
            self._closed = True
            process = self._process
        self._fail_pending(MCPError("MCP stdio closed during a request.", kind="disconnected"))
        if process is None:
            return True
        if process.stdin is not None and self._write_lock.acquire(blocking=False):
            try:
                process.stdin.close()
            except OSError:
                pass
            finally:
                self._write_lock.release()
        for stop, timeout in ((None, 1.0), (process.terminate, 2.0), (process.kill, 2.0)):
            try:
                if stop is not None and process.poll() is None:
                    stop()
                process.wait(timeout=min(timeout, max(0.0, deadline - time.monotonic())))
            except (OSError, subprocess.TimeoutExpired):
                continue
            readers = tuple(reader for reader in (self._reader, self._stderr) if reader is not None)
            for reader in readers:
                reader.join(timeout=max(0.0, deadline - time.monotonic()))
            return not any(reader.is_alive() for reader in readers)
        return False


class HTTPTransport:
    def __init__(self, config: MCPServerConfig, on_message: MessageHandler, on_failure: FailureHandler) -> None:
        self._url = urlsplit(config.endpoint or "")
        self._config = config
        self._on_message = on_message
        self._on_failure = on_failure
        self._lock = threading.Condition()
        self._active: dict[http.client.HTTPConnection, socket.socket | None] = {}
        self._closed = False
        self._stop = threading.Event()
        self._headers: dict[str, str] = {}
        self.session_id: str | None = None
        self.event_stream_ready: bool = False
        self.protocol_version: str | None = None
        self.secrets: set[str] = set()

    def start(self) -> None:
        for key, value in self._config.headers.items():
            resolved = _resolve_value(value, self.secrets)
            self._headers[key] = resolved
            self.secrets.add(resolved)
            if key.lower() == "authorization" and resolved.split():
                self.secrets.add(resolved.split()[-1])
        if self._config.authorization:
            value = _resolve_value(self._config.authorization, self.secrets)
            self._headers["Authorization"] = value
            self.secrets.add(value)
            if value.split():
                self.secrets.add(value.split()[-1])
        for value in self._headers.values():
            if not value or value[0] in " \t" or any(char in value for char in "\r\n\x00") or not _latin_1(value):
                raise MCPError("MCP resolved an invalid header value.", kind="authorization", not_sent=True)

    def _connection(self, timeout: float) -> http.client.HTTPConnection:
        factory = http.client.HTTPSConnection if self._url.scheme == "https" else http.client.HTTPConnection
        return factory(self._url.hostname, self._url.port, timeout=timeout)

    @property
    def _path(self) -> str:
        path = self._url.path or "/"
        return f"{path}?{self._url.query}" if self._url.query else path

    @contextmanager
    def _open(
        self, method: str, timeout: float, *, payload: WireMessage | None = None,
        closing: bool = False,
    ) -> Iterator[tuple[http.client.HTTPResponse, socket.socket]]:
        data = json.dumps(payload, allow_nan=False).encode("ascii") if payload is not None else None
        deadline = time.monotonic() + timeout
        connection = self._connection(timeout)
        connection.response_class = partial(
            _MCPHTTPResponse, stop=threading.Event() if closing else self._stop,
            deadline=deadline, event_stream=method == "GET",
        )
        attempted = False
        with self._lock:
            if self._closed and not closing:
                raise MCPError("MCP HTTP is closed.", kind="disconnected", not_sent=True)
            self._active[connection] = None
            session_id = self.session_id
        headers = {
            "Accept": "text/event-stream" if method == "GET" else "application/json, text/event-stream",
            **self._headers,
        }
        if session_id:
            headers["Mcp-Session-Id"] = session_id
        if self.protocol_version:
            headers["MCP-Protocol-Version"] = self.protocol_version
        if payload is not None:
            headers["Content-Type"] = "application/json"
        try:
            connection.connect()
            stream = connection.sock
            assert stream is not None
            with self._lock:
                if self._closed and not closing:
                    raise MCPError("MCP HTTP was closed before sending.", kind="disconnected", not_sent=True)
                self._active[connection] = stream
            attempted = True
            connection.request(method, self._path, body=data, headers=headers)
            with connection.getresponse() as response:
                yield response, stream
        except TimeoutError:
            raise MCPError("MCP HTTP request timed out.", kind="timeout", not_sent=not attempted) from None
        except (OSError, http.client.HTTPException):
            raise MCPError("MCP HTTP connection interrupted.", kind="disconnected", not_sent=not attempted) from None
        except UnicodeError:
            raise MCPError("MCP HTTP target or headers could not be encoded.", kind="configuration", not_sent=True) from None
        finally:
            connection.close()
            with self._lock:
                self._active.pop(connection, None)
                self._lock.notify_all()

    def request(self, payload: WireMessage, timeout: float) -> WireMessage:
        with self._open("POST", timeout, payload=payload) as (response, _):
            self._require_success(response.status)
            if payload["method"] == "initialize":
                session_id = response.headers.get("Mcp-Session-Id")
                if session_id is not None and not re.fullmatch(r"[!-~]+", session_id):
                    raise MCPError("MCP HTTP returned an invalid session ID.")
                self.session_id = session_id
                if session_id:
                    self.secrets.add(session_id)
            if "id" not in payload:
                return {}
            actual = response.headers.get_content_type()
            if actual == "text/event-stream":
                for message in _event_messages(response):
                    if "method" in message:
                        self._on_message(message)
                    elif type(message.get("id")) is int and message["id"] == payload["id"]:
                        return message
                raise MCPError("MCP HTTP ended before sending a matching response.", kind="disconnected")
            return _json_message(response.read())

    def _require_success(self, status: int) -> None:
        if status in {401, 403}:
            raise MCPError("MCP HTTP credentials were rejected.", kind="authorization", not_sent=True)
        if status == 404 and self.session_id:
            raise MCPError("MCP HTTP server rejected the previous session.", kind="disconnected", not_sent=True)
        if status in {429, 503}:
            raise MCPError(f"MCP HTTP returned status {status}.", kind="transient")
        if not 200 <= status < 300:
            raise MCPError(f"MCP HTTP returned status {status}.")

    def start_events(self) -> None:
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self) -> None:
        try:
            with self._open("GET", self._config.timeout_seconds) as (response, _):
                # Servers can send notifications on POST streams without offering a separate GET stream.
                if response.status == 405:
                    return
                self._require_success(response.status)
                if response.headers.get_content_type() != "text/event-stream":
                    raise MCPError("MCP HTTP returned an invalid notification stream.")
                self.event_stream_ready = True
                for message in _event_messages(response):
                    if "method" in message:
                        self._on_message(message)
                raise MCPError("MCP HTTP notification stream ended.", kind="disconnected")
        except MCPError as error:
            self._on_failure(error)
        except (OSError, UnicodeError):
            self._on_failure(MCPError("MCP HTTP notification stream broke.", kind="disconnected"))
        finally:
            self.event_stream_ready = False

    def close(self) -> bool:
        deadline = time.monotonic() + _CLOSE_TIMEOUT
        with self._lock:
            if self._closed:
                return True
            self._closed = True
            self._stop.set()
            streams = tuple(self._active.values())
        for stream in streams:
            if stream is not None:
                try:
                    stream.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        with self._lock:
            confirmed = self._lock.wait_for(lambda: not self._active, timeout=max(0.0, deadline - time.monotonic()))
        remaining = deadline - time.monotonic()
        if confirmed and self.session_id and remaining > 0:
            try:
                with self._open("DELETE", min(1.0, remaining), closing=True):
                    pass
            except MCPError:
                pass
        return confirmed


class _MCPHTTPResponse(http.client.HTTPResponse):
    def __init__(self, stream: socket.socket, *args: Any, stop: threading.Event,
                 deadline: float, event_stream: bool, **kwargs: Any) -> None:
        super().__init__(stream, *args, **kwargs)
        self.fp.close()
        self._cancellable_reader = _CancellableHTTPReader(stream, stop, deadline)
        self._event_stream = event_stream
        self.fp = io.BufferedReader(self._cancellable_reader)

    def begin(self) -> None:
        super().begin()
        # _open owns the socket. In particular, a Windows blocking recv is not
        # reliably interrupted by shutdown() once the HTTP parser owns a file.
        self.will_close = False
        if self._event_stream and self.headers.get_content_type() == "text/event-stream":
            self._cancellable_reader.deadline = None


class _CancellableHTTPReader(io.RawIOBase):
    def __init__(self, stream: socket.socket, stop: threading.Event, deadline: float) -> None:
        self._stream = stream
        self._stop = stop
        self.deadline: float | None = deadline

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        while not self._stop.is_set():
            remaining = 0.25 if self.deadline is None else self.deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            self._stream.settimeout(min(0.25, remaining))
            try:
                return self._stream.recv_into(buffer)
            except TimeoutError:
                continue
        return 0


def _event_messages(response: http.client.HTTPResponse) -> Iterator[WireMessage]:
    data: list[bytes] = []
    for line in response:
        line = line.rstrip(b"\r\n")
        if not line:
            if data:
                yield _json_message(b"\n".join(data))
                data.clear()
        elif line.startswith(b"data:"):
            data.append(line[5:].removeprefix(b" "))
    if data:
        yield _json_message(b"\n".join(data))


def _latin_1(value: str) -> bool:
    return all(ord(char) <= 255 for char in value)
