"""读取公开 LongDS 采集的 SDK 与 HTTP 原件，按真实派发计量。"""
from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from personal_agent.application.bash_execution.models import Digest
from personal_agent.capabilities.contracts.model import (
    ModelTransportDiagnostics, ProviderExceptionFrame, ProviderFailureDiagnostics,
)
from personal_agent.capabilities.contracts.model_usage import (
    ModelUsageSample, TokenSubtotal, summarize_model_usage,
)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ObservedProviderMessage(BaseModel):
    """Unmodified external SDK message; usage audit does not certify its role."""
    model_config = ConfigDict(extra="allow", frozen=True)
    role: str
    content: str | None = None


class ObservedProviderChoice(BaseModel):
    model_config = ConfigDict(extra="allow", frozen=True)
    index: int
    finish_reason: str | None = None
    message: ObservedProviderMessage


class ObservedProviderCompletion(BaseModel):
    """Provider 拥有的完整响应；用量字段缺失时仍保留其余真实内容。"""
    model_config = ConfigDict(extra="allow", frozen=True)
    id: str
    object: Literal["chat.completion"]
    created: int
    model: str
    choices: tuple[ObservedProviderChoice, ...]
    usage: dict[str, JsonValue] | None = None


class SdkResponseObservation(_Strict):
    candidate_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    attempt_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    observation: Literal["before_capacity_admission"]
    operation: str
    completed: bool
    candidate_body_sha256: Digest | None = None
    response: ObservedProviderCompletion | None = None
    exception_type: str | None = None
    provider_diagnostics: ProviderFailureDiagnostics | None = None
    reason_code: str | None = None
    body_observation_error: str | None = None
    wall_seconds: float = Field(ge=0, allow_inf_nan=False)


class HttpSendObservation(_Strict):
    send_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    observation: Literal["httpx_client_send_invoked"]
    candidate_ids_on_client: tuple[str, ...]
    provider_host: str
    method: str
    path: str
    response_received: bool
    request_body_sha256: Digest | None = None
    request_body_bytes: int | None = Field(default=None, ge=0)
    status_code: int | None = None
    exception_type: str | None = None
    exception_chain: tuple[ProviderExceptionFrame, ...] = ()
    transport: ModelTransportDiagnostics | None = None
    body_observation_error: str | None = None
    wall_seconds: float = Field(ge=0, allow_inf_nan=False)


class GenerationTokenBreakdown(_Strict):
    input_tokens: TokenSubtotal
    output_tokens: TokenSubtotal
    cache_read_tokens: TokenSubtotal
    cache_write_tokens: TokenSubtotal
    cache_miss_input_tokens: TokenSubtotal
    uncached_input_tokens: TokenSubtotal | None = None
    cache_hit_rate: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)


class GenerationUsage(_Strict):
    physical_model_requests: int = Field(ge=0)
    known_tokens: int = Field(ge=0)
    unknown_usage_attempts: int = Field(ge=0)
    token_breakdown: GenerationTokenBreakdown

    def reaches_case_limit(self, limit: int, *, preceding_known_tokens: int) -> bool:
        return preceding_known_tokens + self.known_tokens >= limit


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode("utf-8")


def _digest(value: object) -> str:
    return sha256(_json_bytes(value)).hexdigest()


def _load(path: Path):
    return json.loads(path.read_bytes())


def read_generation_usage(directory: Path) -> GenerationUsage:
    """Fold complete responses once per physical attempt, including protocol retries."""
    candidates: dict[str, list[Path]] = defaultdict(list)
    for path in sorted(directory.glob("*.candidate.request.json")):
        kwargs = _load(path)
        wire = {key: value for key, value in kwargs.items() if key != "extra_body"}
        wire.update(kwargs.get("extra_body") or {})
        candidates[_digest(wire)].append(path)
    http: dict[str, list[Path]] = defaultdict(list)
    body_ids = {path.name.split(".")[0] for path in directory.glob("*.http.request.json")}
    response_ids = {path.name.split(".")[0] for path in directory.glob("*.http.response.json")}
    if response_ids - body_ids:
        raise ValueError("实际 HTTP send 缺完整 body；须保留未知并另审观察失败，不能少计物理请求")
    for path in sorted(directory.glob("*.http.request.json")):
        http[_digest(_load(path))].append(path)
    samples: list[ModelUsageSample] = []
    for digest, paths in http.items():
        matching = candidates.get(digest, [])
        if not matching:
            raise ValueError("实际 HTTP body 无对应 SDK kwargs，不能推测其归属或费用")
        candidate_ids = {path.name.split(".")[0] for path in matching}
        sends_by_candidate: set[str] = set()
        for path in paths:
            sidecar = path.with_name(path.name.replace(".request.json", ".response.json"))
            if not sidecar.is_file():
                continue
            observation = HttpSendObservation.model_validate_json(sidecar.read_bytes())
            if (observation.send_id != path.name.split(".")[0]
                    or observation.request_body_sha256 != sha256(path.read_bytes()).hexdigest()
                    or observation.body_observation_error):
                raise ValueError("实际 HTTP sidecar 与原 body 不一致或观察失败")
            associated = candidate_ids.intersection(observation.candidate_ids_on_client)
            if len(associated) != 1:
                raise ValueError("HTTP 尝试不能唯一关联同一请求体的 SDK 候选")
            sends_by_candidate.update(associated)
        for candidate in matching:
            response = candidate.with_name(candidate.name.replace(".request.json", ".response.json"))
            if not response.is_file():
                continue
            record = SdkResponseObservation.model_validate_json(response.read_bytes())
            if (record.candidate_id != candidate.name.split(".")[0]
                    or record.candidate_body_sha256 != sha256(candidate.read_bytes()).hexdigest()
                    or record.body_observation_error):
                raise ValueError("SDK 观察与候选原件不一致或观察失败")
            if not record.completed:
                continue
            actual = record.response
            if actual is None:
                raise ValueError("SDK completed 缺实际响应")
            if record.candidate_id not in sends_by_candidate:
                raise ValueError("完整 SDK 响应缺少同一候选的 HTTP 尝试")
            samples.append(ModelUsageSample.from_provider(actual.usage))
    for digest, paths in candidates.items():
        if digest in http:
            continue
        for path in paths:
            response = path.with_name(path.name.replace(".request.json", ".response.json"))
            if response.is_file() and SdkResponseObservation.model_validate_json(response.read_bytes()).completed:
                raise ValueError("完整 SDK 响应没有真实 HTTP 观察，不能宣称物理费用完整")
    missing_responses = len(body_ids) - len(samples)
    summary = summarize_model_usage(samples)
    return GenerationUsage(
        physical_model_requests=len(body_ids),
        known_tokens=summary.known_tokens,
        unknown_usage_attempts=missing_responses + summary.unknown_total_attempts,
        token_breakdown=GenerationTokenBreakdown(
            input_tokens=summary.input_tokens, output_tokens=summary.output_tokens,
            cache_read_tokens=summary.cache_read_tokens, cache_write_tokens=summary.cache_write_tokens,
            cache_miss_input_tokens=summary.cache_miss_input_tokens,
            uncached_input_tokens=summary.uncached_input_tokens, cache_hit_rate=summary.cache_hit_rate,
        ),
    )
