"""Run one blind, real-time ARE environment; only benchmark app tools are served."""

import argparse
import asyncio
import inspect
import json
import secrets
import socket
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import uvicorn
from are.simulation.benchmark.scenario_loader import load_scenario
from are.simulation.data_handler.exporter import JsonScenarioExporter
from are.simulation.environment import Environment, EnvironmentConfig
from are.simulation.notification_system import MessageType
from are.simulation.scenarios.scenario_imported_from_json.utils import preprocess_scenario
from are.simulation.utils import make_serializable
from mcp.server.fastmcp import FastMCP
from mcp.types import TextContent, ToolAnnotations

from .prepare import PUBLIC_APPS, sha256, write_json


def notifications(env):
    now = datetime.fromtimestamp(env.time_manager.time(), tz=timezone.utc)
    return env.notification_system.message_queue.get_by_timestamp(now)


def app_function(tool):
    """Preserve ARE's typed public arguments, defaults and return formatting."""
    def invoke(**kwargs):
        if kwargs.get("attachment_path"):
            raise ValueError("This text-only scenario does not accept file attachments.")
        return make_serializable(tool(**kwargs))

    invoke.__name__ = tool.name
    invoke.__signature__ = inspect.Signature([
        inspect.Parameter(arg.name, inspect.Parameter.KEYWORD_ONLY, annotation=arg.type_obj,
                          default=arg.default if arg.has_default else inspect.Parameter.empty)
        for arg in tool.args
    ])
    return invoke


class WorldTools(FastMCP):
    def __init__(self, scenario, env, path: str):
        super().__init__("Gaia2", streamable_http_path=path, stateless_http=True, json_response=True)
        self.accepting = False
        self.lock = threading.Lock()
        self.env = env
        self.wall_clock = {}
        for app in scenario.apps:
            for tool in app.get_tools():
                if app.name not in PUBLIC_APPS | {"SystemApp"} or tool.func_name == "download_attachment":
                    continue
                description = tool.function_description or tool.name
                if any(arg.name == "attachment_path" for arg in tool.args):
                    description += " This scenario supports text messages only."
                self.add_tool(app_function(tool), name=tool.name, description=description,
                              annotations=ToolAnnotations(readOnlyHint=not tool.write_operation),
                              structured_output=False)

    async def call_tool(self, name, arguments):
        with self.lock:
            if not self.accepting:
                raise ValueError("The benchmark observation window is closed.")
            previous = {e.event_id for e in self.env.event_log.list_view()}
            wall_start = time.time()
            try:
                result = await super().call_tool(name, arguments)
                notice = notifications(self.env)
                if notice:
                    return [*result, *(TextContent(type="text", text=m.message) for m in notice)]
                return result
            finally:
                for event in self.env.event_log.list_view():
                    if event.event_id not in previous and event.event_type.value == "AGENT":
                        self.wall_clock[event.event_id] = wall_start


def captured_events(env):
    return [JsonScenarioExporter.convert_completed_event(event).model_dump(mode="json")
            for event in env.event_log.list_view()]


def sent_messages(events):
    messages = []
    for event in events:
        action = event["action"]
        if (event["event_type"] == "AGENT" and not event["metadata"]["exception"]
                and action["app"] == "Messages" and action["function"] == "send_message"):
            args = {item["name"]: item["value"] for item in action["args"]}
            messages.append({"event_id": event["event_id"], "timestamp": event["event_time"],
                             "user_id": args["user_id"], "content": args["content"]})
    return messages


def serve(public: Path, output: Path) -> None:
    definition = public.read_bytes()
    prompt = json.loads(definition)["events"][0]["action"]["args"][0]["value"]
    scenario, _ = load_scenario(definition, str(public), load_completed_events=False)
    if scenario is None:
        raise ValueError("ARE could not import the prepared public environment")
    preprocess_scenario(scenario)
    if scenario.time_increment_in_seconds != 1:
        raise ValueError("Time scenario requires a different clock configuration")
    env = Environment(EnvironmentConfig(start_time=scenario.start_time, exit_when_no_events=False))
    path = "/" + secrets.token_urlsafe(32) + "/mcp"
    mcp = WorldTools(scenario, env, path)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(mcp.streamable_http_app(), log_level="warning", access_log=False))
        http = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        http.start()
        while not server.started:
            if not http.is_alive():
                raise RuntimeError("ARE MCP transport failed to start")
            time.sleep(0.05)
        tools = [t.model_dump(mode="json", exclude_none=True) for t in asyncio.run(mcp.list_tools())]
        write_json(output / "tools.json", tools)
        write_json(output / "ready.json", {"url": f"http://127.0.0.1:{port}{path}/", "prompt": prompt})
        started = False
        try:
            for command in sys.stdin:
                command = command.strip()
                if command == "start" and not started:
                    wall_start = time.time()
                    env.run(scenario, wait_for_end=False)
                    started = True
                    deadline = time.monotonic() + 15
                    while not any(m.message_type == MessageType.USER_MESSAGE for m in notifications(env)):
                        if time.monotonic() >= deadline:
                            raise RuntimeError("ARE did not deliver the initial USER event")
                        time.sleep(0.05)
                    delivered = env.get_app("AgentUserInterface").get_all_messages_from_user()[-1]
                    if delivered.content != prompt:
                        raise ValueError("ARE delivered a different task")
                    mcp.accepting = True
                    write_json(output / "started.json", {"start_time": scenario.start_time,
                               "simulator_time": env.time_manager.time(), "rate": 1,
                               "ingress_notification_consumed": True,
                               "wall_timestamp": wall_start})
                elif command.startswith("poll "):
                    index = int(command.split()[1])
                    write_json(output / f"poll-{index}.json", sent_messages(captured_events(env)))
                elif command == "seal":
                    break
                else:
                    raise ValueError("Invalid world control command")
        finally:
            with mcp.lock:
                mcp.accepting = False
            wall_end = time.time()
            sim_end = env.time_manager.time()
            if started:
                env.stop()
                env.join()
            events = captured_events(env)
            write_json(output / "events.json", events)
            write_json(output / "wall-times.json", mcp.wall_clock)
            write_json(output / "seal.json", {
                "started": started, "public_sha256": sha256(public),
                "started_sha256": sha256(output / "started.json") if (output / "started.json").is_file() else None,
                "sealed_wall_timestamp": wall_end, "sealed_simulator_timestamp": sim_end,
                "wall_times_sha256": sha256(output / "wall-times.json"),
                "events_sha256": sha256(output / "events.json"), "tools_sha256": sha256(output / "tools.json"),
                "event_count": len(events), "messages": sent_messages(events),
            })
            server.should_exit = True
            http.join(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    serve(args.public, args.output)
