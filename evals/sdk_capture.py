"""只读封存候选模型输入和实际 HTTP 发送；不改变生产请求或规则。"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
from hashlib import sha256
import json
from pathlib import Path
from threading import Lock
from time import monotonic
from uuid import uuid4


def redact_payload(value):
    if isinstance(value, dict):
        return {key: "[redacted]" if str(key).lower() in {
            "api_key", "authorization", "password", "secret", "access_token", "cookie", "extra_headers",
        } else redact_payload(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_payload(item) for item in value]
    return value


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")


@dataclass
class _Candidate:
    directory: Path
    operation: str
    kwargs_id: int
    candidate_id: str = field(default_factory=lambda: uuid4().hex)
    started: float = field(default_factory=monotonic)
    request_digest: str | None = None
    observation_error: str | None = None

    def save_request(self, kwargs) -> None:
        try:
            body = _json_bytes(redact_payload(kwargs))
            self.request_digest = sha256(body).hexdigest()
            (self.directory / f"{self.candidate_id}.candidate.request.json").write_bytes(body)
        except (ValueError, TypeError) as exc:
            self.observation_error = type(exc).__name__

    def finish(self, *, attempt_id: str | None = None, completion=None, error: BaseException | None = None) -> None:
        record = {
            "candidate_id": self.candidate_id, "observation": "before_capacity_admission",
            "operation": self.operation, "completed": completion is not None,
            "candidate_body_sha256": self.request_digest, "body_observation_error": self.observation_error,
            "wall_seconds": monotonic() - self.started,
        }
        if attempt_id is not None:
            record["attempt_id"] = attempt_id
        if completion is not None:
            record["response"] = completion.payload.model_dump(mode="json", exclude_unset=True)
        if error is not None:
            record["exception_type"] = type(error).__name__
            if (diagnostics := getattr(error, "diagnostics", None)) is not None:
                record["provider_diagnostics"] = diagnostics.model_dump(exclude_none=True)
            if hasattr(error, "reason_code"):
                record["reason_code"] = error.reason_code
        path = self.directory / f"{self.candidate_id}.candidate.response.json"
        temporary = path.with_suffix(".pending")
        temporary.write_bytes(_json_bytes(record))
        temporary.replace(path)


def install_acceptance_observer(directory: Path, *, mounted: bool = False) -> None:
    """Archive candidate kwargs, actual HTTP sends and the worker's final SDK response."""
    import httpx

    from personal_agent.infra.structured_model import ModelCallDeadlineExceeded, OpenAIModelClient
    from personal_agent.infra.model_transport import model_transport_snapshot, provider_exception_chain

    if mounted:
        if any(directory.iterdir()):
            raise FileExistsError(f"SDK capture mount already contains evidence: {directory}")
        # A bind mount already exists. Claim it atomically before installing process-wide observers.
        (directory / ".capture-owner").touch(exist_ok=False)
    else:
        directory.mkdir(parents=True, exist_ok=False)
    original_receive = OpenAIModelClient._receive_response
    original_capacity = OpenAIModelClient._check_send_capacity
    original_completion = OpenAIModelClient._sdk_completion
    original_send = httpx.Client.send

    # The provider worker receives the same kwargs object that passed admission.
    # Hand the candidate to that worker once, including when the caller times out.
    pending: dict[int, _Candidate] = {}
    caller_candidate: ContextVar[_Candidate | None] = ContextVar("eval_candidate", default=None)
    http_scope: ContextVar[tuple[httpx.Client, str] | None] = ContextVar("eval_provider_send", default=None)
    lock = Lock()

    @wraps(original_send)
    def observed_send(http_client, request, *args, **kwargs):
        bound = http_scope.get()
        if bound is None or bound[0] is not http_client:
            return original_send(http_client, request, *args, **kwargs)
        send_id = uuid4().hex
        record: dict[str, object] = {
            "send_id": send_id,
            "observation": "httpx_client_send_invoked",
            "candidate_ids_on_client": (bound[1],),
            "provider_host": request.url.host,
            "method": request.method,
            "path": request.url.path,
            "response_received": False,
        }
        started = monotonic()
        transport_source = request
        try:
            body = request.content
            # JSON bytes are saved as sent; never include request headers.
            json.loads(body)
            record["request_body_sha256"] = sha256(body).hexdigest()
            record["request_body_bytes"] = len(body)
            (directory / f"{send_id}.http.request.json").write_bytes(body)
        except (ValueError, TypeError, RuntimeError) as error:
            record["body_observation_error"] = type(error).__name__
        try:
            response = original_send(http_client, request, *args, **kwargs)
            transport_source = response.request
            record.update(response_received=True, status_code=response.status_code)
            return response
        except BaseException as error:
            transport_source = error
            record["exception_type"] = type(error).__name__
            record["exception_chain"] = [frame.model_dump(exclude_none=True) for frame in
                                         provider_exception_chain(error, request.headers.get("authorization", "").removeprefix("Bearer "))]
            raise
        finally:
            transport = model_transport_snapshot(transport_source)
            if transport is not None:
                record["transport"] = transport.model_dump(exclude_none=True)
            record["wall_seconds"] = monotonic() - started
            (directory / f"{send_id}.http.response.json").write_bytes(_json_bytes(record))

    @wraps(original_receive)
    def observed_receive(self, *args, **kwargs):
        token = caller_candidate.set(None)
        try:
            return original_receive(self, *args, **kwargs)
        except ModelCallDeadlineExceeded:
            # The SDK worker owns its eventual settlement, even after a retry begins.
            raise
        except BaseException as error:
            candidate = caller_candidate.get()
            if candidate is not None:
                with lock:
                    before_dispatch = pending.get(candidate.kwargs_id) is candidate
                    if before_dispatch:
                        del pending[candidate.kwargs_id]
                if before_dispatch:
                    candidate.finish(error=error)
            raise
        finally:
            caller_candidate.reset(token)

    @wraps(original_capacity)
    def observed_capacity(self, operation, kwargs):
        candidate = _Candidate(directory, operation, id(kwargs))
        candidate.save_request(kwargs)
        caller_candidate.set(candidate)
        with lock:
            pending[candidate.kwargs_id] = candidate
        return original_capacity(self, operation, kwargs)

    @wraps(original_completion)
    def observed_completion(self, client, operation, kwargs, attempt, *args, **options):
        with lock:
            candidate = pending.pop(id(kwargs))
        token = http_scope.set((client._client, candidate.candidate_id))
        try:
            completion = original_completion(self, client, operation, kwargs, attempt, *args, **options)
        except BaseException as error:
            candidate.finish(attempt_id=attempt.attempt_id, error=error)
            raise
        else:
            candidate.finish(attempt_id=attempt.attempt_id, completion=completion)
            return completion
        finally:
            http_scope.reset(token)

    httpx.Client.send = observed_send
    OpenAIModelClient._receive_response = observed_receive
    OpenAIModelClient._check_send_capacity = observed_capacity
    OpenAIModelClient._sdk_completion = observed_completion
