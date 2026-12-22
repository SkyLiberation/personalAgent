"""Keep the Deep Agents runtime and secrets out of the evaluator's dependencies and argv."""

import json
import os
from pathlib import Path
import subprocess

from personal_agent.kernel.config_models import MCPServerConfig
from .agents import Delivery, ModelSettings, OUTPUT_TOKENS, TREE_BUDGET


DEEPAGENTS_TIMEOUT_SECONDS = 30 * 60
PACKAGES = {"deepagents": "0.7.53", "langchain": "1.7.0", "langgraph": "1.3.4",
            "langchain-openai": "1.8.10", "langchain-mcp-adapters": "0.3.2"}


def run_graph(python: Path, out: Path, cfg: MCPServerConfig, question: str | None,
              model: ModelSettings, secret: str) -> Delivery | None:
    options = {"packages": PACKAGES, "model": model.model, "base_url": str(model.base_url), "key": secret,
               "endpoint": str(cfg.endpoint), "headers": cfg.headers, "names": [t.remote_name for t in cfg.tools],
               "question": question, "budget": TREE_BUDGET.model_dump(), "timeout": DEEPAGENTS_TIMEOUT_SECONDS,
               "output_tokens": OUTPUT_TOKENS, "mcp_timeout": cfg.timeout_seconds}
    worker = Path(__file__).with_name("deepagents_worker.py")
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "SYSTEMROOT", "PATH", "USERPROFILE", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA", "HOME",
        "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "SSL_CERT_FILE",
    }}
    env["LANGSMITH_TRACING"] = "false"
    subprocess.run([str(python), "-B", "-I", "-X", "utf8", str(worker)], cwd=out, env=env,
                   input=json.dumps(options).encode(), check=True, timeout=DEEPAGENTS_TIMEOUT_SECONDS + 60, capture_output=True)
    result = Delivery.model_validate_json((out / "deepagents-result.json").read_bytes())
    if question is None:
        if result.reason != "preflight":
            raise RuntimeError(result.error or "Deep Agents preflight failed")
        return None
    return result
