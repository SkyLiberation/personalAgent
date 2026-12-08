import type { ObservationFrame, ObservedTurn, PlanModeSelection, SessionGoalView, SessionInputReceipt } from "./api";
import type { SandboxSelection } from "./sessionSandboxApi";

export type SessionProjection = {
  seq: number;
  cursor: string;
  turns: ObservedTurn[];
  inputs: SessionInputReceipt[];
  goal: SessionGoalView;
  planSelection: PlanModeSelection | null;
  sandboxMode: SandboxSelection | null;
};

export class ObservationGap extends Error {}

export function applyObservation(current: SessionProjection | undefined, frame: ObservationFrame): SessionProjection {
  if (frame.type === "snapshot") {
    if (current && !frame.reset && frame.as_of_seq <= current.seq) return current;
    return {seq: frame.as_of_seq, cursor: frame.cursor, turns: frame.turns, inputs: frame.inputs, goal: frame.goal,
      planSelection: frame.plan_selection, sandboxMode: frame.sandbox_mode};
  }
  if (current && frame.through_seq <= current.seq) return current;
  if (!current || current.seq !== frame.after_seq || frame.through_seq <= frame.after_seq
      || !Array.isArray(frame.items) || frame.items.length !== frame.through_seq - frame.after_seq
      || frame.items.some((item, index) => item?.seq !== frame.after_seq + index + 1
        || !Array.isArray(item.items) || item.items.some((change) => typeof change?.kind !== "string"))) {
    throw new ObservationGap("会话观察位置不连续");
  }
  const turns = new Map(current.turns.map((turn) => [turn.turn_id, turn]));
  for (const turn of frame.turns) turns.set(turn.turn_id, turn);
  const inputs = new Map(current.inputs.map((input) => [input.client_request_id, input]));
  for (const input of frame.inputs) inputs.set(input.client_request_id, input);
  return {seq: frame.through_seq, cursor: frame.cursor,
    turns: Array.from(turns.values()).sort((a, b) => a.number - b.number),
    inputs: Array.from(inputs.values()).sort((a, b) => a.sequence - b.sequence),
    goal: frame.goal ?? current.goal,
    planSelection: frame.plan_selection_changed ? frame.plan_selection : current.planSelection,
    sandboxMode: frame.sandbox_mode ?? current.sandboxMode};
}
