"""从封存的 τ² 轨迹还原协作顺序，供核对询问、指导与设备复测。"""

import argparse
from collections import defaultdict, deque
from pathlib import Path

from pydantic import BaseModel
from tau2.data_model.message import AssistantMessage, ToolMessage, UserMessage
from tau2.data_model.simulation import SimulationRun
from tau2.domains.telecom.environment import get_environment
from tau2.environment.toolkit import ToolType


class Action(BaseModel):
    turn: int
    role: str
    tool: str
    kind: ToolType
    result_turn: int
    error: bool
    preceding_agent_message: int | None
    device_result: str | None


class CollaborationReview(BaseModel):
    task_id: str
    dialogue: dict[int, str]
    actions: list[Action]
    last_successful_write: int | None
    subsequent_device_reads: list[int]


def review(sim: SimulationRun) -> CollaborationReview:
    env = get_environment()
    toolkits = {"assistant": env.tools, "user": env.user_tools}
    receipts = defaultdict(deque)
    for message in sim.messages:
        if isinstance(message, ToolMessage):
            receipts[message.requestor, message.id].append(message)
    previous_agent = None
    last_write = None
    dialogue = {}
    actions = []
    for m in sim.messages:
        if not isinstance(m, (AssistantMessage, UserMessage)):
            continue
        if not m.is_tool_call():
            dialogue[m.turn_idx] = f"{m.role}: {m.content}"
            if m.role == "assistant":
                previous_agent = m.turn_idx
            continue
        for call in m.tool_calls:
            pending = receipts[call.requestor, call.id]
            if not pending:
                # A simulation can terminate at the step limit before executing the call.
                continue
            receipt = pending.popleft()
            if receipt.turn_idx <= m.turn_idx:
                raise ValueError("Tool receipt precedes its call")
            kind = toolkits[m.role].tool_type(call.name)
            actions.append(Action(turn=m.turn_idx, role=m.role, tool=call.name, kind=kind,
                                  result_turn=receipt.turn_idx, error=receipt.error,
                                  preceding_agent_message=previous_agent,
                                  device_result=receipt.content if m.role == "user" else None))
            if kind == ToolType.WRITE and not receipt.error:
                last_write = receipt.turn_idx
    reads = [action.result_turn for action in actions if action.role == "user" and action.kind == ToolType.READ
             and not action.error and last_write is not None and action.result_turn > last_write]
    return CollaborationReview(task_id=sim.task_id, dialogue=dialogue, actions=actions,
                               last_successful_write=last_write, subsequent_device_reads=reads)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("simulation", type=Path)
    args = parser.parse_args()
    print(review(SimulationRun.model_validate_json(args.simulation.read_bytes())).model_dump_json(indent=2))
