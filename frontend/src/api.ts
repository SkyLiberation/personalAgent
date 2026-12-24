import type { SandboxSelection } from "./sessionSandboxApi";

export type GraphNodeRef = {
  uuid: string;
  name: string;
  labels?: string[];
  summary?: string;
};

export type GraphEdgeRef = {
  uuid: string;
  fact: string;
  source_node_uuid?: string;
  target_node_uuid?: string;
  source_node_name?: string;
  target_node_name?: string;
  episodes?: string[];
};

export type GraphFactRef = {
  fact: string;
  edge_uuid?: string;
  source_node_name?: string;
  target_node_name?: string;
  episode_uuids?: string[];
};

export type Note = {
  id: string;
  user_id: string;
  source_type?: string;
  source_ref?: string | null;
  graph_sync_status?: "idle" | "pending" | "synced" | "failed";
  graph_sync_error?: string | null;
  title: string;
  content: string;
  summary: string;
  tags: string[];
  related_note_ids: string[];
  graph_episode_uuid?: string | null;
  entity_names?: string[];
  relation_facts?: string[];
  graph_node_refs?: GraphNodeRef[];
  graph_edge_refs?: GraphEdgeRef[];
  graph_fact_refs?: GraphFactRef[];
  parent_note_id?: string | null;
  chunk_index?: number | null;
  source_span?: string | null;
  created_at: string;
  updated_at: string;
};

export type ReviewCard = {
  id: string;
  note_id: string;
  prompt: string;
  answer_hint: string;
  interval_days: number;
  due_at: string;
  last_reviewed_at?: string | null;
};

export type ReviewFeedbackOutcome = "remembered" | "forgotten" | "later";

export type ReviewFeedbackResponse = {
  ok: boolean;
  short_id: string;
  outcome: ReviewFeedbackOutcome;
  review_card_id?: string | null;
  delivery_id?: string | null;
  message: string;
  error?: string | null;
};

export type Citation = {
  note_id: string;
  title: string;
  snippet: string;
  relation_fact?: string | null;
};

export type DigestResponse = {
  message: string;
  recent_notes: Note[];
  due_reviews: ReviewCard[];
};

export type GraphSyncResponse = {
  note: Note;
  queued: boolean;
};

export type AskHistoryItem = {
  id: string;
  user_id: string;
  session_id: string;
  question: string;
  answer: string;
  citations: Citation[];
  graph_enabled: boolean;
  created_at: string;
};

export type ResetDebugDataResponse = {
  deleted_notes: number;
  deleted_reviews: number;
  deleted_upload_files: number;
  deleted_graph_nodes: number;
  deleted_pending_actions: number;
  deleted_cross_session_artifacts: number;
  deleted_checkpoints: number;
  deleted_checkpoint_blobs: number;
  deleted_checkpoint_writes: number;
  deleted_checkpoint_migrations: number;
  truncated_postgres_tables: number;
  deleted_postgres_rows: number;
};

const API_KEY_STORAGE_KEY = "personal-agent-api-key";

let _cachedApiKey: string | null = null;

export function getApiKey(): string | null {
  if (_cachedApiKey !== null) {
    return _cachedApiKey || null;
  }
  try {
    _cachedApiKey = localStorage.getItem(API_KEY_STORAGE_KEY) || "";
  } catch {
    _cachedApiKey = "";
  }
  return _cachedApiKey || null;
}

export function setApiKey(key: string): void {
  _cachedApiKey = key;
  try {
    if (key) {
      localStorage.setItem(API_KEY_STORAGE_KEY, key);
    } else {
      localStorage.removeItem(API_KEY_STORAGE_KEY);
    }
  } catch {
    // localStorage unavailable
  }
}

function authHeaders(): Record<string, string> {
  const key = getApiKey();
  if (!key) return {};
  return { "X-API-Key": key };
}

async function requestJson<T>(input: RequestInfo, init?: RequestInit): Promise<T> {
  const response = await fetch(input, {
    headers: {
      "Content-Type": "application/json",
      ...authHeaders(),
      ...(init?.headers ?? {}),
    },
    ...init,
  });

  if (!response.ok) {
    throw new Error(`Request failed: ${response.status}`);
  }

  return (await response.json()) as T;
}

async function requestFormData<T>(input: RequestInfo, init?: RequestInit): Promise<T> {
  const response = await fetch(input, {
    headers: {
      ...authHeaders(),
      ...(init?.headers ?? {}),
    },
    ...init,
  });
  if (!response.ok) {
    throw new Error(`Request failed: ${response.status}`);
  }
  return (await response.json()) as T;
}

export function fetchNotes(userId = "default"): Promise<Note[]> {
  return requestJson<Note[]>(`/api/notes?user_id=${encodeURIComponent(userId)}`);
}

export function fetchDigest(userId = "default"): Promise<DigestResponse> {
  return requestJson<DigestResponse>(`/api/digest?user_id=${encodeURIComponent(userId)}`);
}

export function submitReviewFeedback(
  reviewCardId: string,
  outcome: ReviewFeedbackOutcome,
  userId = "default",
): Promise<ReviewFeedbackResponse> {
  return requestJson<ReviewFeedbackResponse>(
    `/api/review/cards/${encodeURIComponent(reviewCardId)}/feedback`,
    {
      method: "POST",
      body: JSON.stringify({ outcome, user_id: userId }),
    },
  );
}

export type GraphTopologyNode = {
  id: string;
  name: string;
  labels?: string[];
  summary?: string;
};

export type GraphTopologyLink = {
  source: string;
  target: string;
  fact: string;
  uuid?: string;
};

export type GraphTopology = {
  nodes: GraphTopologyNode[];
  links: GraphTopologyLink[];
  error?: string;
};

export function fetchGraphTopology(userId = "default"): Promise<GraphTopology> {
  return requestJson<GraphTopology>(`/api/graph/topology?user_id=${encodeURIComponent(userId)}`);
}

export type ExecutionStep = {
  step_id: string;
  action_type: string;
  description: string;
  tool_name?: string | null;
  tool_input?: Record<string, unknown>;
  depends_on?: string[];
  expected_output?: string;
  success_criteria?: string;
  risk_level?: string;
  requires_confirmation?: boolean;
  on_failure?: string;
  status: string;
  retry_count?: number;
  validation_warnings?: string[];
  output_label?: string;
  output_title?: string;
  output_preview?: string;
};

export type SessionInput = { client_request_id: string; text: string } & (
  | {mode: "followup"; input_artifact_refs?: ConversationArtifactRef[]; plan_mode?: boolean}
  | {mode: "steer"; target_turn_id: string}
);

export type SessionInputReceipt = {
  client_request_id: string;
  session_id: string;
  mode: SessionInput["mode"];
  sequence: number;
  state: "queued" | "bound" | "withdrawn" | "undelivered";
  target_turn_id: string | null;
  bound_turn_id: string | null;
  after_step: number | null;
  blocked_by_turn_id: string | null;
  reason: string | null;
  text: string | null;
};


type ConversationTurnIdentity = { turn_id: string; session_id: string };
export type ConversationArtifactRef = {
  resource_type: "artifact";
  resource_id: string;
  revision: number;
  owner: { tenant_id: string; user_id: string };
};

export function isConversationArtifactRef(value: unknown): value is ConversationArtifactRef {
  if (!value || typeof value !== "object") return false;
  return "resource_type" in value && value.resource_type === "artifact"
    && "resource_id" in value && typeof value.resource_id === "string" && value.resource_id.length > 0
    && "revision" in value && typeof value.revision === "number" && Number.isSafeInteger(value.revision) && value.revision > 0
    && "owner" in value && !!value.owner && typeof value.owner === "object"
    && "tenant_id" in value.owner && typeof value.owner.tenant_id === "string"
    && "user_id" in value.owner && typeof value.owner.user_id === "string";
}

export type ConversationResource = {
  resource: { filename: string; resource_ref: ConversationArtifactRef };
  download_url: string;
};

export function uploadConversationAttachment(file: File, signal: AbortSignal): Promise<ConversationResource> {
  const body = new FormData();
  body.append("file", file);
  return requestFormData<ConversationResource>("/api/artifacts/upload", {method: "POST", body, signal});
}
export type ConversationVisibleMessage = {
  kind: "request" | "supplement" | "question_reply" | "progress" | "waiting" | "answer" | "notice";
  text: string;
  source: { turn_id: string; revision: number; seq: number; ordinal: number; item_no: number; slot: string };
};

type ActiveTurnOperation = {
  step_no: number;
  invocation_id: string;
  revision: number;
} & (
  | {kind: "model_preparing"; attempt_id: string | null}
  | {kind: "model_waiting"; attempt_id: string}
  | {kind: "tool_processing"; call_id: string; name: string}
);

export type TurnActivity = {
  state: "pending" | "waiting_user" | "waiting_results" | "finished";
  active: ActiveTurnOperation[];
};

type ConversationFailureDetail = {
  message: string;
  reason_code: string;
  failure_stage: string;
  provider_status_code?: number | null;
  provider_response_complete?: boolean | null;
};

type ModelProviderFailure = { reason: string; status_code: number | null };

export type PlanReview = {
  plan_id: string;
  revision: number;
  markdown: string;
  call_id: string;
  step_no: number;
};

export type PlanReviewDecision = "approve" | "revise" | "cancel";

type WorkspaceChange =
  | {kind: "create_directory"; path: string}
  | {kind: "move_file"; source: string; destination: string};

export type PendingInteraction =
  | {type: "user-questions/request"; intent: "question"; request_id: string; question: string}
  | {type: "user-questions/request"; intent: "plan-review"; request_id: string; plan: PlanReview}
  | {type: "approval/request"; request_id: string; command_digest: string; reason: string; details:
      | {kind: "workspace"; changes: WorkspaceChange[]}
      | {kind: "mcp"; server_id: string; tool_name: string; arguments: Record<string, unknown>}};

export type UserQuestionAnswer =
  | {answer: string}
  | {plan_id: string; revision: number; decision: PlanReviewDecision; feedback?: string};

export type PlanModeView = {
  plan_id: string;
  phase: "planning" | "review" | "approved" | "cancelled";
  reviews: PlanReview[];
  decisions: {plan_id: string; revision: number; decision: PlanReviewDecision; feedback: string | null}[];
};

export type PlanModeCommand = {action: "enter" | "cancel"; client_request_id: string; target_turn_id?: string};

export type PlanModeSelection = {
  action: PlanModeCommand["action"];
  client_request_id: string;
  target_turn_id: string | null;
  state: "queued" | "applied" | "cancelled" | "refused";
  reason: string | null;
};

type TodoVersionRef = {task_turn_id: string; writer_turn_id: string; list_id: string; revision: number};
type TodoItemRef = TodoVersionRef & {item_id: string};

export type TodoSnapshot = {
  ref: TodoVersionRef;
  items: {item_id: string; content: string; status: "pending" | "in_progress" | "completed"}[];
};

export type ObservedTurn = {
  turn_id: string;
  activity: TurnActivity;
  pending_interaction: PendingInteraction | null;
  plan_mode: PlanModeView | null;
  todo: TodoSnapshot | null;
  goal_round: { goal_id: string; revision: number; round_number: number; objective: string; max_goal_rounds: number } | null;
  job_result_origin_turn_id: string | null;
  disposition: string;
  failure: ConversationFailureDetail | null;
  model_retry: { retry_at: string } | null;
  messages: ConversationVisibleMessage[];
  input_artifacts: ConversationResource[];
  resources: ConversationResource[];
  task_origin: boolean;
  revision: number;
  number: number;
  closed_steps: number[];
};

export type SessionGoalView = {
  goal: { id: string; revision: number; objective: string; phase: "active" | "paused" | "blocked" | "complete";
    roundsStarted: number; maxGoalRounds: number; blockedReason?: { message: string } } | null;
  activation?: "armed" | "disarmed";
};

export async function sessionGoal(sessionId: string, options: {command?: string; signal?: AbortSignal}): Promise<SessionGoalView> {
  const response = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}/goal`, {
    headers: { ...authHeaders(), "Content-Type": "application/json" }, signal: options.signal,
    method: options.command === undefined ? "GET" : "POST",
    body: options.command === undefined ? undefined : JSON.stringify({text: options.command}),
  });
  const result = await response.json();
  if (!response.ok) throw new ConversationTurnError(response.status, result.detail);
  return result;
}

type ObservationView = {
  session_id: string;
  cursor: string;
  turns: ObservedTurn[];
  inputs: SessionInputReceipt[];
  plan_selection: PlanModeSelection | null;
  sandbox_mode: SandboxSelection | null;
};

export type ObservationFrame =
  | (ObservationView & {type: "snapshot"; as_of_seq: number; goal: SessionGoalView; reset: boolean})
  | (ObservationView & {type: "changes"; after_seq: number; through_seq: number;
      items: {seq: number; items: {kind: string}[]}[]; goal: SessionGoalView | null; plan_selection_changed: boolean});

type ObservationEvent = ObservationFrame | {type: "heartbeat"};

type ConversationTurnResult = ConversationTurnIdentity & ({
  answer: string;
  disposition: string;
  resources: ConversationResource[];
} | { disposition: "waiting_model_retry"; retry_at: string });

export class ConversationTurnError extends Error {
  constructor(readonly status: number, readonly detail: unknown) {
    super(conversationErrorMessage(detail) ?? `对话请求失败（${status}）。`);
  }
}

function conversationErrorMessage(detail: unknown): string | undefined {
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object" && "code" in detail) {
    const messages: Record<string, string> = {
      target_closed: "这一轮已关闭补充，可以把草稿排到下一轮。",
      request_conflict: "这条请求标识已用于不同的消息。",
      already_bound: "这条消息已接入，无法撤回。",
      session_exists: "会话已创建，请重试。",
    };
    if (typeof detail.code === "string" && messages[detail.code]) return messages[detail.code];
  }
  if (detail && typeof detail === "object" && "message" in detail && typeof detail.message === "string") {
    return detail.message;
  }
}

const inputsPath = (sessionId: string) => "/api/sessions/" + encodeURIComponent(sessionId) + "/inputs";

export async function conversationRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(path, {
    ...init, headers: { "Content-Type": "application/json", ...authHeaders() },
  });
  if (!response.ok) {
    const value = await response.json().catch(() => null);
    throw new ConversationTurnError(response.status, value?.detail);
  }
  return response.json();
}

export function createSession(requestId: string, signal?: AbortSignal): Promise<{
  session_id: string; created_at: string; preset: string;
}> {
  return conversationRequest("/api/sessions", {
    method: "POST", body: JSON.stringify({ client_request_id: requestId }), signal,
  });
}

export function submitSessionInput(sessionId: string, input: SessionInput): Promise<SessionInputReceipt> {
  return conversationRequest(inputsPath(sessionId), {method: "POST", body: JSON.stringify(input)});
}

export function withdrawSessionInput(sessionId: string, requestId: string): Promise<SessionInputReceipt> {
  return conversationRequest(inputsPath(sessionId) + "/" + encodeURIComponent(requestId), {method: "DELETE"});
}

export async function stopConversationTurn(sessionId: string, turnId: string): Promise<void> {
  await conversationRequest(`/api/sessions/${encodeURIComponent(sessionId)}/turns/${encodeURIComponent(turnId)}/stop`,
    {method: "POST"});
}

export function setSessionPlanMode(sessionId: string, command: PlanModeCommand): Promise<PlanModeSelection> {
  return conversationRequest(`/api/sessions/${encodeURIComponent(sessionId)}/plan-mode`, {
    method: "PUT", body: JSON.stringify(command),
  });
}

function interactionPath(sessionId: string, turnId: string) {
  return "/api/sessions/" + encodeURIComponent(sessionId) + "/turns/" + encodeURIComponent(turnId);
}

export async function answerUserQuestion(sessionId: string, turnId: string, requestId: string,
                                         answer: UserQuestionAnswer): Promise<void> {
  await conversationRequest(interactionPath(sessionId, turnId) + "/questions/" + encodeURIComponent(requestId) + "/answer", {
    method: "POST", body: JSON.stringify(answer),
  });
}

export async function decideApproval(sessionId: string, turnId: string, requestId: string,
                                     commandDigest: string, decision: "approve" | "reject"): Promise<void> {
  await conversationRequest(interactionPath(sessionId, turnId) + "/approvals/" + encodeURIComponent(requestId) + "/decision", {
    method: "POST", body: JSON.stringify({command_digest: commandDigest, decision}),
  });
}

function isActiveTurnOperation(value: unknown): value is ActiveTurnOperation {
  if (typeof value !== "object" || value === null || !("kind" in value)
      || !("step_no" in value) || !Number.isSafeInteger(value.step_no)
      || !("invocation_id" in value) || typeof value.invocation_id !== "string"
      || !("revision" in value) || !Number.isSafeInteger(value.revision)) {
    return false;
  }
  switch (value.kind) {
    case "model_preparing":
      return "attempt_id" in value && (typeof value.attempt_id === "string" || value.attempt_id === null);
    case "model_waiting":
      return "attempt_id" in value && typeof value.attempt_id === "string";
    case "tool_processing":
      return "call_id" in value && typeof value.call_id === "string" && "name" in value && typeof value.name === "string";
    default:
      return false;
  }
}

function hasTurnActivity(turn: unknown): boolean {
  if (typeof turn !== "object" || turn === null || !("activity" in turn) || !("pending_interaction" in turn)
      || !("model_retry" in turn) || !("failure" in turn)) return false;
  const {model_retry, failure} = turn;
  if (model_retry !== null && (typeof model_retry !== "object" || !("retry_at" in model_retry)
      || typeof model_retry.retry_at !== "string" || !Number.isFinite(Date.parse(model_retry.retry_at)))) return false;
  if (failure !== null && (typeof failure !== "object" || !("reason_code" in failure) || !("message" in failure)
      || typeof failure.reason_code !== "string" || typeof failure.message !== "string")) return false;
  const {activity} = turn;
  return typeof activity === "object" && activity !== null
    && "state" in activity && (activity.state === "pending" || activity.state === "waiting_user"
      || activity.state === "waiting_results" || activity.state === "finished")
    && (activity.state === "waiting_user") === (turn.pending_interaction !== null)
    && "active" in activity && Array.isArray(activity.active) && activity.active.every(isActiveTurnOperation);
}

export async function observeConversationSession(
  sessionId: string, cursor: string | undefined, signal: AbortSignal,
  onEvent: (event: ObservationEvent) => void,
): Promise<void> {
  const base = "/api/sessions/" + encodeURIComponent(sessionId) + "/observe";
  const response = await fetch(base + (cursor ? "?after=" + encodeURIComponent(cursor) : ""), {
    headers: { Accept: "text/event-stream", ...authHeaders() }, signal,
  });
  if (!response.ok) throw new ConversationTurnError(response.status, undefined);
  if (!response.headers.get("content-type")?.startsWith("text/event-stream") || !response.body) {
    throw new Error("对话服务未返回事件流。");
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) return;
      buffer += decoder.decode(chunk.value, {stream: true});
      let boundary = /\r?\n\r?\n/.exec(buffer);
      while (boundary) {
        const lines = buffer.slice(0, boundary.index).split(/\r?\n/);
        buffer = buffer.slice(boundary.index + boundary[0].length);
        const type = lines.find((line) => line.startsWith("event:"))?.slice(6).trim();
        if (type === "snapshot" || type === "changes") {
          const data = lines.filter((line) => line.startsWith("data:")).map((line) => line.slice(5).trimStart()).join("\n");
          const value: unknown = JSON.parse(data);
          const id = lines.find((line) => line.startsWith("id:"))?.slice(3).trim();
          if (typeof value !== "object" || value === null || !("session_id" in value) || value.session_id !== sessionId
              || !("cursor" in value) || typeof id !== "string" || id !== value.cursor) {
            throw new Error("会话观察返回了不一致的位置。");
          }
          if (!("turns" in value) || !Array.isArray(value.turns) || !value.turns.every(hasTurnActivity)) {
            throw new Error("会话观察返回了无效的轮次活动。");
          }
          onEvent({...value, type} as ObservationFrame);
        } else if (lines.includes(": observing")) {
          onEvent({type: "heartbeat"});
        }
        boundary = /\r?\n\r?\n/.exec(buffer);
      }
    }
  } finally {
    await reader.cancel().catch(() => {});
  }
}

export async function resumeConversationTurn(
  sessionId: string,
  turnId: string,
  signal?: AbortSignal,
): Promise<ConversationTurnResult> {
  const response = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}/turns/${encodeURIComponent(turnId)}/resume`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify({}),
    signal,
  });
  const value = await response.json().catch(() => null) as {
    detail?: unknown;
    turn_id?: unknown;
    session_id?: unknown;
    message?: { content?: unknown };
    disposition?: unknown;
    retry_at?: unknown;
    resources?: ConversationResource[];
  } | null;
  if (!response.ok) throw new ConversationTurnError(response.status, value?.detail);
  if (value?.turn_id !== turnId || typeof value.session_id !== "string") {
    throw new Error("对话服务返回了无效的恢复结果。");
  }
  if (response.status === 202 && value.disposition === "waiting_model_retry" && typeof value.retry_at === "string"
      && Number.isFinite(Date.parse(value.retry_at))) {
    return {turn_id: turnId, session_id: value.session_id, disposition: value.disposition, retry_at: value.retry_at};
  }
  if (response.status !== 200 || typeof value.message?.content !== "string" || typeof value.disposition !== "string") {
    throw new Error("对话服务返回了无效的恢复结果。");
  }
  return {
    turn_id: value.turn_id,
    session_id: value.session_id,
    answer: value.message.content,
    disposition: value.disposition,
    resources: value.resources ?? [],
  };
}

export type ConversationSessionSummary = { session_id: string; title: string; latest_turn_id: string | null };

export function fetchConversationSessions(signal: AbortSignal): Promise<ConversationSessionSummary[]> {
  return requestJson("/api/sessions", {signal});
}

export type ConversationMetrics = {
  snapshot: {
    trace_revision: number;
    audit_status: "available" | "unauthorized" | "unavailable";
    audit_sample: {collected_at: string; rows_digest: string} | null;
    model_calls: {
      invocation_id: string; step_no: number | null; operation: string;
      replaces_invocation_id: string | null; replaced_by_invocation_id: string | null;
      attempts: { lifecycle: { attempt_id: string; dispatched: boolean; caller_timed_out: boolean;
        decode_status: string | null; failure: ModelProviderFailure | null; elapsed_ms: number | null;
        retry_of_attempt_id: string | null; protocol_repair_no: number | null };
        original_status: "available" | "missing" | "corrupt" | "unavailable" | "not_received";
        usage: { total_tokens: number | null } }[];
    }[];
    tool_steps: {step_no: number; calls: {call_id: string; model_tool_name: string | null;
      gateway: {status: "unauthorized" | "unavailable" | "not_found" | "local_handled" | "recorded" |
        "binding_unverified" | "ambiguous"; attempts: number | null; known_attempts: number | null;
        unsettled: boolean; audit_ids: number[]};
      conversation: {rejection_phase: "before_dispatch" | "after_result" | null; rejection_scope: "call" | "batch" | null;
        todo_item: TodoItemRef | null};
      next_request: {status: "included" | "feedback" | "summary_reference" | "not_included" | "no_next_step" |
        "insufficient_evidence" | "conflict"; variant: "original" | "shortened" | null;
        position: [string, number, string | null] | null}}[]}[];
    audit_rows: {audit_id: number; tool_name: string; physical_attempts: {
      attempt_id: string; duration_ms: number | null; caller_timed_out_at: string | null}[]}[];
  };
  metrics: {key: string; label: string; value: number | null; unit: string;
    observed: number; eligible: number; uncovered_calls: number; uncovered_sources: number;
    dimension: string | null; status: string}[];
};

export function fetchConversationMetrics(turn: string, step: number | null, signal: AbortSignal, revision?: number) {
  const path = "/api/conversation/turns/" + encodeURIComponent(turn) + "/metrics";
  const params = new URLSearchParams();
  if (step !== null) params.set("step", String(step));
  if (revision !== undefined) params.set("revision", String(revision));
  return requestJson<ConversationMetrics>(params.size ? path + "?" + params : path, {signal});
}

export type SessionMetrics = {
  session_id: string;
  turns: {turn_id: string; trace_revision: number; audit_status: ConversationMetrics["snapshot"]["audit_status"];
    audit_sample: ConversationMetrics["snapshot"]["audit_sample"]}[];
  metrics: ConversationMetrics["metrics"];
};

export function fetchSessionMetrics(session: string, signal: AbortSignal) {
  return requestJson<SessionMetrics>(`/api/sessions/${encodeURIComponent(session)}/metrics`, { signal });
}

export async function downloadConversationResource(item: ConversationResource): Promise<void> {
  const response = await fetch(item.download_url, { headers: authHeaders() });
  if (!response.ok) throw new ConversationTurnError(response.status, undefined);
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = item.resource.filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export function uploadEntryFile(
  file: File,
  userId = "default",
): Promise<KnowledgeCapturedResource> {
  const body = new FormData();
  body.append("file", file);
  body.append("user_id", userId);
  return requestFormData<KnowledgeCapturedResource>("/api/knowledge/ingest-upload", {
    method: "POST",
    body,
  });
}

export type KnowledgeCapturedResource = {
  resource_ref: { resource_id: string } | null;
  ingest_result: {
    artifact: { artifact_id: string; text: string };
  };
};

export type ProjectReference = {
  project_id: string;
  tenant_id: string;
  user_id: string;
  state: string;
  title: string;
  goal: string;
};

export type InvestigationProjectView = {
  project_id: string;
  state: string;
  last_state_reason: string;
  waiting_reasons: Array<{ code?: string; message?: string }>;
  completion_report?: unknown;
};

export function fetchInvestigationProject(
  reference: ProjectReference,
): Promise<InvestigationProjectView> {
  const params = new URLSearchParams({
    tenant_id: reference.tenant_id,
    user_id: reference.user_id,
  });
  return requestJson<InvestigationProjectView>(
    `/api/investigation-projects/${encodeURIComponent(reference.project_id)}?${params.toString()}`,
  );
}

export function setInvestigationProjectPaused(
  reference: ProjectReference,
  paused: boolean,
): Promise<InvestigationProjectView> {
  return requestJson<InvestigationProjectView>(
    `/api/investigation-projects/${encodeURIComponent(reference.project_id)}/${paused ? "pause" : "resume"}`,
    {
      method: "POST",
      body: JSON.stringify({
        tenant_id: reference.tenant_id,
        user_id: reference.user_id,
      }),
    },
  );
}

export type KnowledgeGroundedAnswer = {
  answer: string;
  grounding_status: "supported" | "weak_evidence" | "unsupported";
};

export function askKnowledge(
  question: string,
  userId = "default",
): Promise<KnowledgeGroundedAnswer> {
  return requestJson<KnowledgeGroundedAnswer>("/api/knowledge/ask", {
    method: "POST",
    body: JSON.stringify({ question, user_id: userId }),
  });
}

export function retryGraphSync(noteId: string): Promise<GraphSyncResponse> {
  return requestJson<GraphSyncResponse>(`/api/notes/${encodeURIComponent(noteId)}/graph-sync`, {
    method: "POST",
  });
}

export function resetDebugData(): Promise<ResetDebugDataResponse> {
  return requestJson<ResetDebugDataResponse>("/api/debug/reset-database", {
    method: "POST",
  });
}

// ---- Pending Actions (HITL) ----

export type PendingActionItem = {
  id: string;
  user_id: string;
  action_type: string;
  target_id: string;
  title: string;
  description: string;
  status: "pending" | "confirmed" | "rejected" | "expired" | "executed";
  payload?: Record<string, unknown>;
  token?: string;
  source?: "pending_action";
  created_at: string;
  expires_at: string;
  resolved_at: string | null;
  audit_log?: Array<{ timestamp: string; event: string; actor: string; detail: string }>;
};

export type PendingActionsResponse = {
  items: PendingActionItem[];
};

export function fetchPendingActions(
  userId = "default",
  status?: string
): Promise<PendingActionsResponse> {
  const statusQuery = status ? `&status=${encodeURIComponent(status)}` : "";
  return requestJson<PendingActionsResponse>(
    `/api/pending-actions?user_id=${encodeURIComponent(userId)}${statusQuery}`
  );
}

export function confirmPendingAction(
  actionId: string,
  token: string,
  userId = "default"
): Promise<{ ok: boolean; detail?: string }> {
  return requestJson<{ ok: boolean; detail?: string }>(
    `/api/pending-actions/${encodeURIComponent(actionId)}/confirm`,
    {
      method: "POST",
      body: JSON.stringify({ token, user_id: userId }),
    }
  );
}

export function rejectPendingAction(
  actionId: string,
  userId = "default",
  reason = ""
): Promise<{ ok: boolean; detail?: string }> {
  return requestJson<{ ok: boolean; detail?: string }>(
    `/api/pending-actions/${encodeURIComponent(actionId)}/reject`,
    {
      method: "POST",
      body: JSON.stringify({ user_id: userId, reason }),
    }
  );
}
