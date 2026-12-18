"""Shared model, tool and budget profile for MCP-only DeepSeek Harness runs."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, PositiveInt

from evals.deepseek_runtime import KEY_ENV
from evals.longDS.run_longds_harness import write_record


OUTPUT_LIMIT = 32_768


@dataclass(frozen=True)
class QuestionTools:
    server_id: str
    descriptions: Mapping[str, str]
    output_contract: str

    @property
    def provider(self) -> str:
        return f"{self.server_id}-model"


class RunBudget(BaseModel):
    max_model_steps: PositiveInt = 40
    max_total_tokens: PositiveInt = 10_000_000


class ModelSettings(BaseModel):
    model: str
    base_url: str
    context_window: int

    @classmethod
    def from_env(cls, values: Mapping[str, str | None]) -> ModelSettings:
        model = values.get("STRUCTURED_MODEL")
        base_url = values.get("STRUCTURED_BASE_URL")
        if not model or not base_url or not urlsplit(base_url).hostname:
            raise ValueError("Expected STRUCTURED_MODEL and STRUCTURED_BASE_URL")
        capacity = json.loads(values.get("STRUCTURED_MODEL_CAPACITY") or "{}")
        return cls(model=model, base_url=base_url,
                   context_window=capacity.get("context_window_tokens", 128_000))


def model_provider(model: ModelSettings, *, output_limit: int | None = OUTPUT_LIMIT) -> dict:
    return {
        "api": "openai-completions", "baseURL": model.base_url, "apiKeyEnv": KEY_ENV,
        "reasoning": "medium", "retryPolicy": {"mode": "normal", "maxRetries": 2},
        "compat": {"supportsDeveloperRole": False, "supportsReasoningEffort": True},
        "models": [{"id": model.model, "contextWindow": model.context_window,
                    **({"maxTokens": output_limit} if output_limit is not None else {}),
                    "reasoningEfforts": {"medium": "medium"}}],
    }


def write_harness_profile(
    directory: Path, port: int | None, model: ModelSettings, budget: RunBudget,
    *, tools: QuestionTools, headers: Mapping[str, str] | None = None, per_turn: bool = False,
) -> Path:
    directory.mkdir()
    extension = Path(__file__).with_name("BrowseComp-Plus") / "harness-budget.mjs"
    (directory / extension.name).write_bytes(extension.read_bytes())
    rows = [
        *({"id": name, "disabled": True} for name in (
            "llm-deepseek", "tool-fs", "tool-working-directory", "persistent-bash", "persistent-pwsh",
            "terminal-bash", "terminal-pwsh", "mcp-resources",
        )),
        {"id": "sessions", "config": {"root": "/dsh-records/sessions", "compression": "none"}},
        {"id": "agent-loop", "config": {"maxParallelToolCalls": 1}},
        {"insert": [
            {"id": "llm-pi-ai", "name": "@deepseek-ai/dsh-llm-pi-ai", "config": {"providers": {tools.provider: model_provider(model)}}},
            {"id": f"{tools.server_id}-mcp", "name": "@deepseek-ai/dsh-mcp-client", "config": {
                "serverName": tools.server_id, "transport": "streamable-http",
                "url": f"http://host.docker.internal:{port}/mcp", "toolCallTimeoutMs": 90_000,
                **({"headers": dict(headers)} if headers else {}),
                "failOnStartupError": True, "toolLoading": "eager",
            }},
            {"id": "eval-budget", "name": "/dsh-config/harness-budget.mjs", "config": {
                **({"per_turn": True} if per_turn else {}),
                **budget.model_dump(mode="json"), "receipt": "/dsh-records/effective-budget.json",
            }},
        ]},
    ]
    if port is None:
        rows[-1]["insert"] = [plugin for plugin in rows[-1]["insert"]
                              if plugin["id"] != f"{tools.server_id}-mcp"]
    path = directory / "cordis.json"
    write_record(path, rows)
    return path
