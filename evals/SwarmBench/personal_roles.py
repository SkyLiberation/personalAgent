"""Batch Download permissions and independent audit of the Web session tree."""

from hashlib import sha256
import json

from evals.longDS.run_longds_harness import write_record
from personal_agent.application.conversation.deferred_results import parent_task
from personal_agent.application.conversation.session_inbox import submitted_turn_id
from personal_agent.plugins.session.session_persistence_jsonl.infra.model_originals import (
    FileModelInvocationOriginals,
)
from personal_agent.plugins.session.session_persistence_jsonl.infra.reader import (
    JsonlSessionReader,
)
from personal_agent.kernel.config_models import Preset
from personal_agent.kernel.contracts.tool import ConversationToolProfile

from .batch import WORKER_PRESET


COMMUNICATION = ("send_to_agent", "list_agents", "wait_agent")
GROUPS = ("conversation_control", "delegation", "agent_teams")
LEAD = Preset(
    id="lead",
    children=(WORKER_PRESET,),
    plugins=("budget", "agent-communication", "delegation", "history", "compaction-tool-result-pruner"),
    tools=ConversationToolProfile(enabled_groups=GROUPS, allow=("start_agent", *COMMUNICATION)),
)


def worker_preset(business_tools: set[str]) -> Preset:
    return Preset(
        id=WORKER_PRESET,
        plugins=("budget", "agent-communication", "delegation", "mcp"),
        tools=ConversationToolProfile(
            enabled_groups=(*GROUPS, "extensions"),
            allow=(*COMMUNICATION, *sorted(business_tools)),
        ),
    )


def _wire_inventories(trace, originals):
    for decision in trace.model_decisions:
        for attempt in decision.attempts:
            if not attempt.dispatched:
                continue
            raw = originals.read_wire_request(
                trace.turn_id, decision.invocation_id, attempt.attempt_id
            )
            if (
                raw is None
                or sha256(raw.encode()).hexdigest() != attempt.wire_request_sha256
            ):
                raise ValueError(
                    f"Missing or inconsistent wire request for {trace.turn_id}"
                )
            yield tuple(
                sorted(
                    tool["function"]["name"]
                    for tool in json.loads(raw).get("tools", [])
                )
            )


def _matches_role(trace, preset: Preset) -> bool:
    return trace.agent_binding == preset.binding() and all(
        preset.tools.allows_name(item.capability_id)
        for item in trace.inputs
        if item.kind == "tool_result"
    )


def role_evidence(out, principal, session, result, business_tools):
    """Attribute every request and execution to its real turn, including reactivated peers."""
    root = out / "product-data" / "conversation_journal"
    journal = JsonlSessionReader(root)
    originals = FileModelInvocationOriginals(root)
    roots = journal.session_runs(principal=principal, session_id=session)
    lead_wire = {
        "tool_start_agent",
        "tool_send_to_agent",
        "tool_wait_agent",
        "tool_list_agents",
    }
    worker_wire = (lead_wire - {"tool_start_agent"}) | business_tools
    worker_profile = worker_preset(business_tools)
    lead_inventories = {
        names for trace in roots for names in _wire_inventories(trace, originals)
    }
    lead_calls = [
        item.capability_id
        for trace in roots
        for item in trace.inputs
        if getattr(item, "capability_id", None) in business_tools
    ]
    isolated = (
        bool(lead_inventories)
        and all(_matches_role(trace, LEAD) for trace in roots)
        and all(set(names) == lead_wire for names in lead_inventories)
    )
    # Reservations include peer-triggered reactivations that do not appear in root tool receipts.
    sources = {
        source.activation_id: source
        for trace in roots
        for source in journal.child_activations(parent_task(trace))
    }
    activations = {key: source.child_session_id for key, source in sources.items()}
    child_wire, successes = {}, {}
    for activation, child in activations.items():
        trace = journal.get(submitted_turn_id(principal, child, activation))
        if trace is None:
            isolated = False
            continue
        if trace.input_source != sources[activation]:
            raise ValueError("Child turn does not match the accepted delegation")
        write_record(out / f"{trace.turn_id}.trace.json", trace.model_dump(mode="json"))
        inventories = set(_wire_inventories(trace, originals))
        child_wire[activation] = sorted(inventories)
        if (
            not _matches_role(trace, worker_profile)
            or not inventories
            or any(set(names) != worker_wire for names in inventories)
        ):
            isolated = False
        successes[activation] = [
            item.capability_id
            for item in trace.inputs
            if getattr(item, "status", None) == "succeeded"
            and getattr(item, "capability_id", None) in business_tools
        ]
    claimed = set(result["claimed_results"])
    completed = set(result["successful_results"])
    return {
        "root_wire_inventories": sorted(lead_inventories),
        "root_environment_tools": sorted(
            {n for names in lead_inventories for n in names} & business_tools
        ),
        "root_environment_calls": lead_calls,
        "child_activations": activations,
        "child_wire_inventories": child_wire,
        "successful_child_tools": successes,
        "role_isolation_verified": isolated,
        "child_activations_settled": bool(activations) and set(activations) == claimed,
        "child_environment_success": any(successes.get(key) for key in completed),
    }
