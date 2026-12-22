"""Run the official Deep Agents graph in an isolated Python environment."""

import asyncio
from collections import Counter
from importlib.metadata import version
import json
from pathlib import Path
import sys
from time import time

import httpx
from deepagents import create_deep_agent
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_openai import ChatOpenAI


NOTICE = "任务环境中的业务操作和最终文件交付请使用题目提供的 MCP 工具。内置文件系统仅用于内部草稿，评分器无法读取。"


def save(path: str, value: object) -> None:
    Path(path).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


class ModelClient(httpx.AsyncClient):
    """Keep transport failures separate from provider status codes and usage."""

    async def send(self, request, **kwargs):
        try:
            return await super().send(request, **kwargs)
        except Exception as error:
            seq = request.extensions.get("ms_seq")
            if seq is not None:
                save(f"sdk/{seq:04}.transport.json", {
                    "time": time(), "error": type(error).__name__, "cause": type(error.__cause__).__name__,
                    "status": request.extensions.get("ms_status"),
                })
            raise


class Trace(AsyncCallbackHandler):
    """Observe the entire graph, including nested agents, without copying HTTP headers."""

    def __init__(self, options: dict):
        self.names = set(options["names"])
        self.limit = options["budget"]
        self.calls = 0
        self.aligned = True
        self.usage = Counter()
        self.roles = []
        self.exhausted = False
        Path("sdk").mkdir()

    async def request(self, request: httpx.Request) -> None:
        payload = json.loads(await request.aread())
        if (self.calls >= self.limit["max_model_steps"] or
                self.usage["input"] + self.usage["output"] >= self.limit["max_total_tokens"]):
            self.exhausted = True
            raise RuntimeError("MS-Eval model budget exhausted")
        self.calls += 1
        request.extensions["ms_seq"] = self.calls
        names = {item["function"]["name"] for item in payload.get("tools", [])}
        if names and {n for n in names if "__" in n} != self.names:
            self.aligned = False
        if self.calls == 1 and not self.names <= names:
            self.aligned = False
        save(f"sdk/{self.calls:04}.http.request.json", {"time": time(), "body": payload})

    async def response(self, response: httpx.Response) -> None:
        seq = response.request.extensions["ms_seq"]
        response.request.extensions["ms_status"] = response.status_code
        raw = await response.aread()
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {}
        save(f"sdk/{seq:04}.http.response.json", {"time": time(), "status": response.status_code, "body": payload})
        usage = payload.get("usage") or {}
        if "prompt_tokens" in usage and "completion_tokens" in usage:
            self.usage["input"] += usage["prompt_tokens"]
            self.usage["output"] += usage["completion_tokens"]
            self.usage["cached"] += (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
            self.usage["known"] += 1

    def event(self, kind, run_id, parent_run_id, **fields):
        with Path("tools.jsonl").open("a", encoding="utf-8") as output:
            print(json.dumps({"time": time(), "kind": kind, "run": str(run_id),
                              "parent": str(parent_run_id), **fields}, ensure_ascii=False), file=output)

    async def on_tool_start(self, serialized, input_str, *, run_id, parent_run_id=None, inputs=None, **kwargs):
        name = kwargs.get("name") or (serialized or {}).get("name")
        if name == "task":
            self.roles.append((inputs or {}).get("subagent_type", "unspecified"))
        self.event("start", run_id, parent_run_id, name=name, args=inputs or input_str)

    async def on_tool_end(self, output, *, run_id, parent_run_id=None, **kwargs):
        self.event("end", run_id, parent_run_id, chars=len(str(getattr(output, "content", output))),
                   status=getattr(output, "status", None))

    async def on_tool_error(self, error, *, run_id, parent_run_id=None, **kwargs):
        self.event("error", run_id, parent_run_id, error=type(error).__name__)


async def invoke(options: dict, trace: Trace) -> dict:
    client = MultiServerMCPClient({"mseval": {"transport": "streamable_http", "url": options["endpoint"],
                                              "headers": options["headers"], "timeout": options["mcp_timeout"]}})
    tools = await client.get_tools()
    if len(tools) != len(trace.names) or {t.name for t in tools} != trace.names:
        raise ValueError("MCP tool inventory mismatch")
    hooks = {"request": [trace.request], "response": [trace.response]}
    async with ModelClient(event_hooks=hooks, timeout=60) as http:
        model = ChatOpenAI(model=options["model"], api_key=options["key"], base_url=options["base_url"],
                           max_tokens=options["output_tokens"], timeout=60, max_retries=2,
                           disable_streaming=True, http_async_client=http)
        agent = create_deep_agent(model=model, tools=tools, system_prompt=NOTICE)
        if options["question"] is None:
            return {"reason": "preflight"}
        result = await agent.ainvoke(
            {"messages": [{"role": "user", "content": options["question"]}]},
            config={"callbacks": [trace], "max_concurrency": 2},
        )
        save("scratch-files.json", list(result.get("files") or {}))
        message = result["messages"][-1]
        if result.get("__interrupt__") or message.type != "ai" or message.tool_calls:
            return {"reason": "no_terminal"}
        return {"reason": "completed", "answer": message.text}


async def main():
    options = json.load(sys.stdin)
    packages = {p: version(p) for p in ("deepagents", "langchain", "langgraph", "langchain-openai", "langchain-mcp-adapters")}
    if packages != options["packages"]:
        raise RuntimeError("Unexpected Deep Agents environment")
    trace = Trace(options)
    try:
        async with asyncio.timeout(options["timeout"]):
            delivery = await invoke(options, trace)
    except TimeoutError:
        delivery = {"reason": "error", "error": "Deep Agents timeout"}
    except Exception as error:
        if trace.exhausted:
            delivery = {"reason": "budget_exhausted"}
        else:
            detail = str(error).replace(options["key"], "[redacted]")
            for value in options["headers"].values():
                detail = detail.replace(value, "[redacted]")
            delivery = {"reason": "error", "error": f"{type(error).__name__}: {detail[:500]}"}
    trace.usage["unknown"] = trace.calls - trace.usage.pop("known", 0)
    save("deepagents-metrics.json", {"usage": dict(trace.usage), "roles": trace.roles, "packages": packages})
    save("deepagents-result.json", dict(delivery, aligned_tools=trace.aligned and trace.calls > 0,
                                       model_steps=trace.calls))


if __name__ == "__main__":
    asyncio.run(main())
