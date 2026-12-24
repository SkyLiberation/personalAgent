"""Run the published DSH CLI through its matching Python SDK and Cordis profile."""

from __future__ import annotations

import json
import os
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, Iterator
from uuid import uuid4

from evals.deepseek_runtime import KEY_ENV
from evals.mcp_harness_profile import OUTPUT_LIMIT, ModelSettings, model_provider
from evals.run_deepseek_harness import CHECKOUT, SDK_SOURCE, sha256

from .benchmark import checked_revision
from .memory import MemoryTraffic

if TYPE_CHECKING:
    from deepseek_harness import DeepSeekHarness

DSH_REV = "9e7a0955611d0ce6ad198b8b750cbb90ee1d120b"
VERSIONS = {
    "@deepseek-ai/dsh": "0.3.0-rc.4",
    "@mem0/deepseek-plugin": "0.3.2",
    "mem0ai": "3.0.7",
}
BUDGET = Path(__file__).resolve().parents[1] / "BrowseComp-Plus/harness-budget.mjs"
AUDIT = Path(__file__).resolve().with_name("audit.mjs")
PROVIDER = "timl-model"
MODEL_KEY_ENV = "MINIMAX_API"
TIMEOUT = 1800


@dataclass(frozen=True)
class Runtime:
    node: Path
    modules: Path
    model: ModelSettings

    def verify(self) -> dict[str, str]:
        checked_revision(CHECKOUT, DSH_REV)
        for name, version in VERSIONS.items():
            package = json.loads(
                (self.modules / name / "package.json").read_text(encoding="utf-8")
            )
            if package["version"] != version:
                raise ValueError(f"需要 {name}@{version}")
        return {
            p.name: sha256(p)
            for p in (
                self.node,
                self.modules.parent / "package-lock.json",
                self.modules / "@deepseek-ai/dsh/lib/bin.js",
                self.modules / "@mem0/deepseek-plugin/dist/index.js",
                BUDGET,
                AUDIT,
            )
        }

    def profile(self, directory: Path, host: str, user: str, capture: bool) -> Path:
        config = [
            *(
                {"id": key, "disabled": True}
                for key in (
                    "llm-deepseek",
                    "tool-fs",
                    "persistent-bash",
                    "persistent-pwsh",
                    "terminal-bash",
                    "terminal-pwsh",
                    "working-directory-context",
                )
            ),
            {
                "id": "system-prompt",
                "config": {
                    "includeRuntimeContext": True,
                    "includeHarnessIdentity": False,
                    "personaPrefix": "你是用户的个人助手。请用中文简洁回答。",
                },
            },
            {"id": "agent-loop", "config": {"maxParallelToolCalls": 1}},
            {
                "insert": [
                    {
                        "id": "timl-provider",
                        "name": "@deepseek-ai/dsh-llm-pi-ai",
                        "config": {"providers": {PROVIDER: model_provider(self.model)}},
                    },
                    {
                        "id": "timl-budget",
                        "name": BUDGET.as_posix(),
                        "config": {
                            "max_model_steps": 16,
                            "max_total_tokens": 500000,
                            "per_turn": True,
                            "receipt": str(directory / "budget.json"),
                        },
                    },
                    {
                        "id": "timl-memory",
                        "name": (
                            self.modules / "@mem0/deepseek-plugin/dist/index.js"
                        ).as_posix(),
                        "config": {
                            "host": host,
                            "userId": user,
                            "autoRecall": True,
                            "autoCapture": capture,
                            "allowUserOverride": False,
                        },
                    },
                    {
                        "id": "timl-audit",
                        "name": AUDIT.as_posix(),
                        "config": {"receipt": str(directory / "tools.jsonl")},
                    },
                ]
            },
        ]
        path = directory / "cordis.json"
        path.write_text(
            json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return path


@dataclass
class Host:
    directory: Path
    memory: MemoryTraffic
    sdk: DeepSeekHarness

    def turn(self, name: str, prompt: str) -> tuple[str, float]:
        session_id = uuid4().hex
        self.memory.turn = name
        start = monotonic()
        result = self.sdk.run(prompt, session_id=session_id)
        elapsed = (monotonic() - start) * 1000
        recall_steps: list[int] = []
        step = 0
        for event in result.events:
            if event["type"] == "step/start":
                step = event["data"]["step"]
            if event["type"] == "user/message":
                origin = event["data"]["source"]
                if origin["kind"] == "runtime-context" and any(
                    s["name"] == "mem0:recall" for s in origin.get("sections", [])
                ):
                    recall_steps.append(step)
        trace = {
            "session": session_id,
            "prompt": prompt,
            "finish": result.finish_reason,
            "elapsed_ms": elapsed,
            "response": result.final_response,
            "budget": json.loads((self.directory / "budget.json").read_text()),
            "recall_steps": recall_steps,
            "events": result.events,
        }
        (self.directory / f"{name}.json").write_text(
            json.dumps(trace, ensure_ascii=False), encoding="utf-8"
        )
        if result.finish_reason != "completed" or not result.final_response.strip():
            raise RuntimeError(
                f"{name} 未正常返回答复，结束原因 {result.finish_reason}"
            )
        self.memory.check_traffic()
        if self.memory.capture:
            self.memory.wait_capture()
        return result.final_response, elapsed


@contextmanager
def launch(
    runtime: Runtime, directory: Path, user: str, *, capture: bool, check: bool
) -> Iterator[Host]:
    if str(SDK_SOURCE) not in sys.path:
        sys.path.insert(0, str(SDK_SOURCE))
    from deepseek_harness import DeepSeekHarness

    workspace = directory / "workspace"
    workspace.mkdir(parents=True)
    memory = MemoryTraffic(
        "" if check else os.environ["MEM0_API_KEY"], user, directory, capture
    )
    with memory.listen() as host:
        patch = runtime.profile(directory, host, user, capture)
        cli = runtime.modules / "@deepseek-ai/dsh/lib/bin.js"
        sdk = DeepSeekHarness(
            _launch_args=(
                str(runtime.node),
                str(cli),
                "--profile",
                "sdk-minimal",
                "--patch",
                str(patch),
            ),
            cwd=str(workspace),
            provider=PROVIDER,
            model=runtime.model.model,
            max_tokens=OUTPUT_LIMIT,
            env={
                "DSH_HOME": str(directory / "home"),
                "MEM0_TELEMETRY": "false",
                "MEM0_API_KEY": memory.token,
                MODEL_KEY_ENV: "",
                KEY_ENV: "offline" if check else os.environ[MODEL_KEY_ENV],
            },
            request_timeout_seconds=TIMEOUT,
            initialize_timeout_seconds=60,
            shutdown_timeout_seconds=10,
        )
        try:
            sdk.start()
            tools = json.loads((directory / "tools.jsonl").read_text().splitlines()[-1])
            if (
                tools != ["add_memory", "search_memory"]
                or not (directory / "budget.json").exists()
            ):
                raise RuntimeError(f"DSH 插件装配异常，工具为 {tools}")
            memory.wait_ping()
            yield Host(directory, memory, sdk)
        finally:
            sdk.close()
