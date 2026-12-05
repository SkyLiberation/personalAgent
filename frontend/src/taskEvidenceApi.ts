import { conversationRequest, type ConversationVisibleMessage, type ObservedTurn } from "./api";

export type TaskSource = {
  seq: number;
  ordinal: number;
  item_no: number;
  turn_id: string;
  revision: number | null;
};

export type TaskEntry = { source: TaskSource } & (
  | { kind: "supplement"; client_request_id: string; after_step: number; text: string }
  | { kind: "turn"; phase: "started" | "waiting" | "delivered"; turn: ObservedTurn }
  | { kind: "message"; message: ConversationVisibleMessage }
  | { kind: "work"; work: { kind: "activation" | "job"; id: string }; delivery_id: string;
      state: "received" | "claimed"; status: string; summary: string;
      consumer_turn_id: string | null; step_no: number | null }
);

export type TaskOutcome = {
  session_id: string;
  origin_turn_id: string;
  as_of_seq: number;
  cursor: string;
  next: string | null;
  request: { text: string; source: TaskSource };
  items: TaskEntry[];
};

export async function fetchTaskOutcome(
  sessionId: string, turnId: string, after: string | undefined, signal: AbortSignal,
): Promise<TaskOutcome> {
  const path = `/api/conversation/sessions/${encodeURIComponent(sessionId)}/tasks/${encodeURIComponent(turnId)}`;
  const suffix = after ? "?" + new URLSearchParams({ after }) : "";
  const page = await conversationRequest<TaskOutcome>(path + suffix, { signal });
  if (page.session_id !== sessionId || page.origin_turn_id !== turnId) {
    throw new Error("任务响应与所选请求不一致。");
  }
  return page;
}

export type HistoryNode = {
  id: string;
  turn_id: string;
  kind: string;
  step_no: number | null;
  call_id: string | null;
  active: boolean;
};

export type HistoryBlock = {
  section: "messages" | "model_history";
  index: number;
  part?: string | null;
  sources: string[];
  excerpt?: string | null;
};

export type HistoryRelation = {
  node: HistoryNode;
  excerpt?: string | null;
  replaced_by?: string | null;
  chain: string[];
  replaces: string[];
  source_refs: string[];
  referenced_by: string[];
};

export type InvocationHistory = {
  turn_id: string;
  invocation_id: string;
  request_digest: string;
  status: "available" | "missing" | "conflict";
  position: { turn_id: string; revision: number }[];
  nodes: HistoryNode[];
  blocks: HistoryBlock[];
  matches: HistoryBlock[];
  relation?: HistoryRelation | null;
};

export async function fetchInvocationHistory(
  turnId: string, invocationId: string, query: { node?: string; search?: string }, signal: AbortSignal,
): Promise<InvocationHistory> {
  const path = `/api/conversation/turns/${encodeURIComponent(turnId)}/invocations/${encodeURIComponent(invocationId)}/history`;
  const params = new URLSearchParams();
  if (query.node) params.set("node", query.node);
  if (query.search) params.set("search", query.search);
  const view = await conversationRequest<InvocationHistory>(params.size ? path + "?" + params : path, { signal });
  if (view.turn_id !== turnId || view.invocation_id !== invocationId) {
    throw new Error("历史来源响应与所选调用不一致。");
  }
  return view;
}
