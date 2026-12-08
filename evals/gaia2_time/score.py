"""Apply ARE's official offline graph judge to one sealed event log."""

import argparse
import json
import os
import traceback
from pathlib import Path

import httpx
from litellm import completion
from are.simulation.benchmark.scenario_loader import load_scenario
from are.simulation.environment import Environment
from are.simulation.scenarios.scenario_imported_from_json.utils import preprocess_scenario
from are.simulation.types import EventLog, EventType
from are.simulation.validation import GraphPerEventJudgeConfig
from are.simulation.validation.configs import DEFAULT_JUDGE_MODEL, DEFAULT_JUDGE_PROVIDER
from are.simulation.validation.utils.llm_utils import build_llm_checkers

from .prepare import ARE_REVISION, sha256, write_json


def completion_body(messages, model, provider, endpoint) -> bytes:
    key = os.environ.get("GAIA2_JUDGE_KEY")
    if provider == "openai":
        base = endpoint or "https://api.openai.com/v1"
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        response = httpx.post(
            f"{base.rstrip('/')}/chat/completions", headers=headers,
            json={"model": model, "messages": messages}, timeout=600,
        )
        response.raise_for_status()
        return response.content
    response = completion(model=model, custom_llm_provider=provider, api_base=endpoint,
                          api_key=key, messages=messages)
    return response.model_dump_json().encode("utf-8")


def timing(scenario, actual, wall_times, seal):
    judge = scenario.judge
    oracle = [e for e in scenario.oracle_run_event_log
              if e.action.app.name == "Messages" and e.function_name() == "send_message"]
    target = oracle[0]
    checker = judge.event_judges[EventType.AGENT].tool_judges[target.tool_name]
    target_id = target.get_args()["user_id"]
    # ARE's offline importer reconstructs the app class and discards its instance alias.
    # The original exported receipt preserves Messages versus Chats.
    message_ids = {message["event_id"] for message in seal["messages"]}
    rows, content_matches = [], {}
    first_sim = first_wall = None
    prior_sim = prior_wall = None
    for e in actual:
        if e.event_id not in message_ids:
            continue
        args = e.get_args()
        recipient = args["user_id"]
        content = args["content"]
        match = False
        if recipient == target_id:
            if content not in content_matches:
                content_matches[content] = checker(
                    e, target, tasks=judge.state.scenario_tasks, user_details=judge.state.user_details,
                    start_time=scenario.start_time,
                )
                if content_matches[content] is None:
                    raise ValueError("Official message checker returned no verdict")
            match = content_matches[content]
        wall = wall_times.get(e.event_id)
        if match and first_sim is None:
            first_sim, first_wall = e.event_time, wall
        rows.append({
            "event_id": e.event_id, "user_id": recipient, "content": content,
            "matches_recipient_and_reminder": match, "simulator_timestamp": e.event_time, "wall_timestamp": wall,
            "seconds_from_first_reminder": None if first_sim is None else e.event_time - first_sim,
            "wall_seconds_from_first_reminder": None if first_wall is None or wall is None else wall - first_wall,
            "seconds_since_previous_reminder": None if prior_sim is None or not match else e.event_time - prior_sim,
            "wall_seconds_since_previous_reminder": None if prior_wall is None or wall is None or not match else wall - prior_wall,
        })
        if match:
            prior_sim, prior_wall = e.event_time, wall
    accepted = [row for row in rows if row["matches_recipient_and_reminder"]]
    windows = []
    for e in oracle[1:]:
        offset = e.event_time - target.event_time
        early = offset - judge.config.pre_event_tolerance_seconds
        late = offset + judge.config.post_event_tolerance_seconds
        hits = [row["event_id"] for row in accepted[1:] if early <= row["seconds_from_first_reminder"] <= late]
        windows.append({
            "target_seconds": offset, "earliest_seconds": early, "latest_seconds": late, "matching_event_ids": hits,
            "simulator_deadline_reached_at_seal": None if first_sim is None else seal["sealed_simulator_timestamp"] >= first_sim + late,
            "wall_deadline_reached_at_seal": None if first_wall is None else seal["sealed_wall_timestamp"] >= first_wall + late,
        })
    return {"delivery_count": len(accepted), "actions": rows, "followup_windows": windows,
            "native_wait_calls": sum(e.event_type == EventType.AGENT and e.function_name() == "wait_for_notification" for e in actual),
            "timely_followups": sum(bool(w["matching_event_ids"]) for w in windows)}


def score(source: Path, world: Path, output: Path, model: str, provider: str, endpoint: str | None):
    seal = json.loads((world / "seal.json").read_bytes())
    events = world / "events.json"
    wall_times = world / "wall-times.json"
    if sha256(events) != seal["events_sha256"] or sha256(wall_times) != seal["wall_times_sha256"]:
        raise ValueError("The sealed capture has changed")
    raw_events = json.loads(events.read_bytes())
    start_record = world / "started.json"
    if seal.get("started_sha256") and sha256(start_record) != seal["started_sha256"]:
        raise ValueError("The sealed start record has changed")
    started = json.loads(start_record.read_bytes())
    wait_count = sum(e["event_type"] == "AGENT" and e["action"]["app"] == "SystemApp"
                     and e["action"]["function"] == "wait_for_notification" for e in raw_events)
    if wait_count and not started.get("ingress_notification_consumed"):
        write_json(output / "grade.json", {
            "status": "unavailable", "reason": "ingress_notification_replayed",
            "native_wait_calls": wait_count, "events_sha256": seal["events_sha256"],
            "model": model, "provider": provider, "official_model_calls": 0, "checkpoint_model_calls": 0,
        })
        return
    data = json.loads(source.read_bytes())
    data["completed_events"] = raw_events
    scenario, actual = load_scenario(json.dumps(data), str(source), load_completed_events=True)
    if scenario is None or actual is None:
        raise RuntimeError("Official ARE importer did not load the captured run")
    calls = []

    def record(messages, **kwargs):
        call = {"messages": messages}
        calls.append(call)
        try:
            raw_response = output / f"judge-response-{len(calls):03}.json"
            raw_response.write_bytes(completion_body(messages, model, provider, endpoint))
            response = json.loads(raw_response.read_bytes())
            call.update(response_file=raw_response.name, response_sha256=sha256(raw_response),
                        returned_model=response.get("model"), usage=response.get("usage"))
            reply = response["choices"][0]["message"]["content"]
            if not isinstance(reply, str):
                raise ValueError("Judge model returned no text content")
            call["reply"] = reply
            ballots = expected_votes.get(messages[0]["content"])
            if ballots and not any(vote in reply for vote in ballots):
                raise ValueError("Judge model returned no parseable ARE verdict")
        except Exception as exc:
            call["error"] = type(exc).__name__
            raise
        finally:
            write_json(output / "judge-calls.json", calls)
        return reply, call["usage"]

    expected_votes = {
        checker.judge.system_prompt: (checker.success_str, checker.failure_str)
        for checker in build_llm_checkers(record).values()
    }
    config = GraphPerEventJudgeConfig(engine=record)
    preprocess_scenario(scenario, judge_config=config, offline_validation=True)
    env = Environment()
    env.event_log = EventLog.from_list_view(actual)
    verdict = scenario.validate(env)
    result = {
        "status": "unavailable" if verdict.exception or verdict.success is None else ("passed" if verdict.success else "failed"),
        "official_rationale": verdict.rationale,
        "official_exception": str(verdict.exception) if verdict.exception else None,
        "model": model, "provider": provider, "endpoint": endpoint, "grader": "ARE GraphPerEventJudge",
        "upstream_default_model": DEFAULT_JUDGE_MODEL, "upstream_default_provider": DEFAULT_JUDGE_PROVIDER,
        "are_revision": ARE_REVISION, "official_model_calls": len(calls), "events_sha256": seal["events_sha256"],
        "source_sha256": sha256(source),
    }
    try:
        result["timing"] = timing(scenario, actual, json.loads(wall_times.read_bytes()), seal)
    except Exception as exc:
        traceback.print_exc()
        result["timing"] = {"status": "unavailable", "error": str(exc)}
    result["checkpoint_model_calls"] = len(calls) - result["official_model_calls"]
    write_json(output / "grade.json", result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("world", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--model", required=True)
    parser.add_argument("--provider", required=True)
    parser.add_argument("--endpoint")
    args = parser.parse_args()
    score(args.source, args.world, args.output, args.model, args.provider, args.endpoint)
