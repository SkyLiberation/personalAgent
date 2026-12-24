import { FormEvent, type Dispatch, type SetStateAction, useCallback, useEffect, useRef, useState } from "react";
import {
  ConversationTurnError,
  confirmPendingAction,
  downloadConversationResource,
  fetchConversationSessions,
  createSession,
  type ConversationSessionSummary,
  sessionGoal,
  type SessionGoalView,
  fetchDigest,
  fetchInvestigationProject,
  fetchGraphTopology,
  fetchNotes,
  fetchPendingActions,
  getApiKey,
  rejectPendingAction,
  resetDebugData,
  resumeConversationTurn,
  retryGraphSync,
  setApiKey,
  setInvestigationProjectPaused,
  setSessionPlanMode,
  stopConversationTurn,
  submitSessionInput,
  withdrawSessionInput,
  observeConversationSession,
  type SessionInput,
  type SessionInputReceipt,
  submitReviewFeedback,
  uploadConversationAttachment,
  type AskHistoryItem,
  type Citation,
  type ConversationVisibleMessage,
  type ObservedTurn,
  type PlanModeCommand,
  type PlanModeSelection,
  type DigestResponse,
  type GraphTopology,
  type Note,
  type PendingActionItem,
  type ProjectReference,
  type ExecutionStep,
} from "./api";
import ForceGraph2D from "react-force-graph-2d";
import { ConversationMetricsPanel } from "./ConversationMetricsPanel";
import { ConversationMessageBody, isTurnInputMessage, MarkdownAnswer } from "./ConversationMessageBody";
import { PlanReviewHistory, TodoProgress } from "./PlanModeCards";
import { PendingInteractionCard } from "./PendingInteractionCard";
import { TaskOutcomePanel } from "./TaskOutcomePanel";
import { SessionModelChooser } from "./SessionModelChooser";
import { SessionSandboxChooser } from "./SessionSandboxChooser";
import { applyObservation, ObservationGap, type SessionProjection } from "./sessionObservation";
import type { SandboxSelection } from "./sessionSandboxApi";
import { describeTurnActivity } from "./turnActivity";

function loadUserId(): string {
  try {
    return localStorage.getItem("personal-agent-user-id") || "default";
  } catch {
    return "default";
  }
}

function saveUserId(id: string): void {
  try {
    localStorage.setItem("personal-agent-user-id", id);
  } catch {
    // localStorage unavailable
  }
}

type TabId =
  | "ask"
  | "graph"
  | "digest"
  | "timeline"
  | "memory";

type EntityStat = {
  name: string;
  count: number;
  latestAt: string;
};

type RelationView = {
  fact: string;
  source: string;
  relation: string;
  target: string;
  count: number;
  latestAt: string;
};

type TimelineEvent = {
  id: string;
  title: string;
  createdAt: string;
  summary: string;
  entityNames: string[];
  relationFacts: string[];
};

type AskHistoryView = AskHistoryItem & {
  taskOrigin?: boolean;
  inputArtifacts?: ObservedTurn["input_artifacts"];
  turnNumber?: number;
  traceRevision?: number;
  closedSteps?: number[];
  goalRound?: ObservedTurn["goal_round"];
  pendingInteraction?: ObservedTurn["pending_interaction"];
  planMode?: ObservedTurn["plan_mode"];
  todo?: ObservedTurn["todo"];
  jobResultOriginTurnId?: ObservedTurn["job_result_origin_turn_id"];
  activity: ObservedTurn["activity"];
  disposition: ObservedTurn["disposition"];
  failure: ObservedTurn["failure"];
  model_retry: ObservedTurn["model_retry"];
  turnId?: string;
  messages?: ConversationVisibleMessage[];
  resources?: ObservedTurn["resources"];
  error?: string;
  steps?: ExecutionStep[];
  execution_trace?: string[];
  intents?: string[];
  intent_reason?: string;
  captured_title?: string;
  captured_preview?: string;
  project_reference?: ProjectReference;
  project_state?: string;
  project_status_reason?: string;
};

type SessionSummary = {
  sessionId: string;
  title: string;
  lastQuestion: string;
  updatedAt: string;
  turnCount: number;
};

type ObservationStatus = "connecting" | "live" | "reconnecting" | "unavailable" | "empty";

const TABS: Array<{ id: TabId; label: string; kicker: string }> = [
  { id: "ask", label: "对话", kicker: "问答" },
  { id: "graph", label: "Knowledge Graph", kicker: "图谱" },
  { id: "digest", label: "摘要", kicker: "复习" },
  { id: "timeline", label: "Timeline", kicker: "时间" },
  { id: "memory", label: "记忆", kicker: "归档" },
];

export default function App() {
  const [sessionId, setSessionId] = useState("");
  const [creating, setCreating] = useState(false);
  const creation = useRef<AbortController | null>(null);
  const [activeTab, setActiveTab] = useState<TabId>("ask");
  const [question, setQuestion] = useState("");
  const [sending, setSending] = useState(false);
  const [inbox, setInbox] = useState<SessionInputReceipt[]>([]);
  const [activeTurnId, setActiveTurnId] = useState<string | null>(null);
  const [stoppingTurn, setStoppingTurn] = useState<string | null>(null);
  const [refreshTurnVersion, setRefreshTurnVersion] = useState(0);
  const [notes, setNotes] = useState<Note[]>([]);
  const [digest, setDigest] = useState<DigestResponse | null>(null);
  const [status, setStatus] = useState("Agent 正在准备中。");
  const [selectedEntity, setSelectedEntity] = useState<string | null>(null);
  const [selectedRelationFact, setSelectedRelationFact] = useState<string | null>(null);
  const [askHistory, setAskHistory] = useState<AskHistoryView[]>([]);
  const [allAskHistory, setAllAskHistory] = useState<AskHistoryView[]>([]);
  const [selectedAskId, setSelectedAskId] = useState<string | null>(null);
  const [pendingFile, setPendingFile] = useState<File | null>(null);
  const [isUploading, setIsUploading] = useState(false);
  const [isResettingData, setIsResettingData] = useState(false);
  const [isRetryingGraphSync, setIsRetryingGraphSync] = useState(false);
  const [reviewFeedbackPending, setReviewFeedbackPending] = useState<string | null>(null);
  const [apiKeyInput, setApiKeyInput] = useState(() => getApiKey() || "");
  const [userId, setUserId] = useState(() => loadUserId());
  const [showSettings, setShowSettings] = useState(false);
  const [expandedPlans, setExpandedPlans] = useState<Set<string>>(new Set());
  const [, setPendingActions] = useState<PendingActionItem[]>([]);
  const [historySearchQuery, setHistorySearchQuery] = useState("");
  const [sessionGoalView, setSessionGoalView] = useState<SessionGoalView>({goal: null});
  const [serverSessions, setServerSessions] = useState<ConversationSessionSummary[]>([]);
  const [isSearchingHistory, setIsSearchingHistory] = useState(false);
  const [activeCitationKey, setActiveCitationKey] = useState<string | null>(null);
  const [observation, setObservation] = useState<{key: string; status: ObservationStatus; seq?: number}>();
  const [modelRefresh, setModelRefresh] = useState<{key: string; version: number}>();
  const [planSelectionView, setPlanSelectionView] = useState<{key: string; selection: PlanModeSelection | null}>();
  const [sandboxSelectionView, setSandboxSelectionView] = useState<{key: string; selection: SandboxSelection | null}>();
  const [planDraftKey, setPlanDraftKey] = useState<string | null>(null);
  const [planCommandBusy, setPlanCommandBusy] = useState(false);
  const pendingPlanCommand = useRef<{key: string; command: PlanModeCommand} | null>(null);
  const attachmentUploadRef = useRef<AbortController | null>(null);
  const conversationKey = conversationSessionKey(userId, sessionId);
  const observationStatus = observation?.key === conversationKey ? observation.status : "connecting";
  const observing = observationStatus === "live";
  const activeTurn = askHistory.find((item) => item.turnId === activeTurnId && item.session_id === sessionId && item.user_id === userId);
  const planSelection = planSelectionView?.key === conversationKey ? planSelectionView.selection : null;
  const planDraft = planDraftKey === conversationKey;
  const queuedPlan = planSelection?.action === "enter" && planSelection.state === "queued";
  const activePlanning = activeTurn?.planMode?.phase === "planning";
  const planTarget = observing && !activeTurn?.jobResultOriginTurnId && !activeTurn?.goalRound ? activeTurn?.turnId : undefined;
  const canSteer = observing && !activeTurn?.jobResultOriginTurnId
    && (activeTurn?.activity.state === "pending" || activeTurn?.activity.state === "waiting_results");
  const pendingRequests = observing ? askHistory.filter((item) => item.session_id === sessionId && item.user_id === userId
    && item.turnId && item.pendingInteraction) : [];
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  // Tracks the session the user is actually viewing, so a refresh that started
  // before a session switch can't clobber the newly-opened session's thread.
  const activeSessionRef = useRef(sessionId);
  const projectionRef = useRef<{key: string; value?: SessionProjection}>({key: ""});
  // The digest aggregates a slow graph query; keep at most one digest request
  // in flight so the 8s poll can't pile up long-running requests and starve
  // the browser connection pool (which previously stalled history loading).
  const digestInFlightRef = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    creation.current = controller;
    setCreating(true);
    async function initialize() {
      try {
        const sessions = await fetchConversationSessions(controller.signal);
        if (controller.signal.aborted) return;
        const selected = localStorage.getItem("personal-agent-session-id");
        const existing = sessions.find(item => item.session_id === selected) ?? sessions[0];
        const id = existing && !sessionStorage.getItem(pendingCreation)
          ? existing.session_id : await requestSession(controller.signal);
        if (controller.signal.aborted) return;
        setServerSessions(sessions);
        localStorage.setItem("personal-agent-session-id", id);
        setSessionId(id);
      } catch (error) {
        if (!controller.signal.aborted) setStatus(error instanceof Error ? error.message : "无法打开会话。");
      } finally {
        if (creation.current === controller) {
          creation.current = null;
          setCreating(false);
        }
      }
    }
    void initialize();
    return () => {
      controller.abort();
      creation.current?.abort();
      creation.current = null;
    };
  }, [apiKeyInput]);

  useEffect(() => {
    activeSessionRef.current = sessionId;
  }, [sessionId]);

  useEffect(() => {
    const unconfirmed = readUnconfirmedInput(conversationKey);
    if (unconfirmed) setQuestion((draft) => draft || unconfirmed.text);
  }, [conversationKey]);

  useEffect(() => {
    if (!sessionId) return;
    const controller = new AbortController();
    const retained = projectionRef.current.key === conversationKey
      ? projectionRef.current : {key: conversationKey};
    projectionRef.current = retained;
    let retryTimer: number | undefined;
    let delay = 400;
    let sessionListed = Boolean(retained.value);
    let hasTurn = Boolean(retained.value?.turns.length);
    let hasSessionRecords = sessionListed || askHistory.some((item) => item.session_id === sessionId && item.user_id === userId);

    function setObservationStatus(status: ObservationStatus) {
      const retainedSeq = retained.value?.seq;
      setObservation((current) => {
        const seq = status === "unavailable" || status === "empty" ? undefined : retainedSeq
          ?? (current?.key === conversationKey ? current.seq : undefined);
        if (current?.key === conversationKey && current.status === status && current.seq === seq) return current;
        return {key: conversationKey, status, seq};
      });
    }

    function render(view: SessionProjection) {
      setInbox(view.inputs);
      setSessionGoalView(view.goal);
      setPlanSelectionView({key: conversationKey, selection: view.planSelection});
      setSandboxSelectionView({key: conversationKey, selection: view.sandboxMode});
      const tail = view.turns.at(-1);
      setActiveTurnId(tail && tail.activity.state !== "finished" ? tail.turn_id : null);
      const history = view.turns.map<AskHistoryView>((turn) => {
        return {
          pendingInteraction: turn.pending_interaction, planMode: turn.plan_mode, todo: turn.todo,
          id: turn.turn_id, user_id: userId, session_id: sessionId,
          question: turn.goal_round?.objective ?? turn.messages.find((message) => message.kind === "request")?.text ?? "",
          answer: turn.messages.find((message) => message.kind === "answer")?.text ?? "",
          citations: [], graph_enabled: false, created_at: new Date().toISOString(),
          taskOrigin: turn.task_origin,
          turnId: turn.turn_id, turnNumber: turn.number, traceRevision: turn.revision, closedSteps: turn.closed_steps,
          goalRound: turn.goal_round, jobResultOriginTurnId: turn.job_result_origin_turn_id, inputArtifacts: turn.input_artifacts,
          messages: turn.messages, resources: turn.resources,
          activity: turn.activity, disposition: turn.disposition, failure: turn.failure, model_retry: turn.model_retry,
        };
      }).reverse();
      setAskHistory(history);
      setAllAskHistory((current) => [...history, ...current.filter((item) => item.session_id !== sessionId || item.user_id !== userId)].slice(0, 100));
    }

    function listSessions() {
      void fetchConversationSessions(controller.signal).then((items) => {
        if (!controller.signal.aborted) setServerSessions(items);
      }).catch(() => {});
    }
    async function follow() {
      try {
        let firstEvent = true;
        await observeConversationSession(sessionId, retained.value?.cursor, controller.signal, (event) => {
          if (controller.signal.aborted) return;
          let modelChanged = false;
          if (event.type !== "heartbeat") {
            const view = applyObservation(retained.value, event);
            if (view !== retained.value) {
              render(view);
              modelChanged = event.type === "snapshot" || event.items.some((commit) =>
                commit.items.some(({ kind }) => kind === "model" || kind === "turn" || kind === "activity"));
            }
            retained.value = view;
          }
          if (!retained.value) throw new ObservationGap("会话观察缺少初始快照");
          if (firstEvent || modelChanged) {
            setModelRefresh((previous) => ({key: conversationKey, version: (previous?.version ?? 0) + 1}));
          }
          firstEvent = false;
          hasSessionRecords = true;
          setObservationStatus("live");
          if (!sessionListed || (!hasTurn && retained.value.turns.length > 0)) {
            hasTurn = retained.value.turns.length > 0;
            sessionListed = true;
            listSessions();
          }
          delay = 400;
        });
      } catch (error) {
        if (controller.signal.aborted) return;
        if (error instanceof ConversationTurnError && [401, 403, 404].includes(error.status)) {
          retained.value = undefined;
          setAskHistory([]);
          setAllAskHistory((current) => current.filter((item) => item.session_id !== sessionId || item.user_id !== userId));
          setInbox([]);
          setSessionGoalView({goal: null});
          setPlanSelectionView({key: conversationKey, selection: null});
          setSandboxSelectionView(undefined);
          setActiveTurnId(null);
          setObservationStatus(error.status === 404 && !hasSessionRecords ? "empty" : "unavailable");
          return;
        }
        if (error instanceof ObservationGap || (error instanceof ConversationTurnError && error.status === 400)) {
          retained.value = undefined;
        }
      }
      if (!controller.signal.aborted) {
        setObservationStatus("reconnecting");
        retryTimer = window.setTimeout(() => void follow(), delay);
        delay = Math.min(delay * 2, 5000);
      }
    }
    setObservationStatus("connecting");
    if (retained.value) render(retained.value);
    listSessions();
    void follow();
    return () => {
      controller.abort();
      if (retryTimer !== undefined) window.clearTimeout(retryTimer);
    };
  }, [apiKeyInput, conversationKey, sessionId, userId, refreshTurnVersion]);

  useEffect(() => {
    if (activeCitationKey) {
      // Scroll to highlighted citation text after a short delay for render
      const timer = window.setTimeout(() => {
        const el = document.querySelector("[data-cite-highlight]");
        if (el) {
          el.scrollIntoView({ behavior: "smooth", block: "center" });
        }
      }, 100);
      return () => window.clearTimeout(timer);
    }
  }, [activeCitationKey]);

  useEffect(() => {
    void refreshAll();
    void refreshPendingActions();

    const intervalId = window.setInterval(() => {
      void refreshAll({ silent: true });
      void refreshPendingActions();
    }, 8000);

    return () => {
      window.clearInterval(intervalId);
      closeConversationStream();
    };
  }, [sessionId]);

  async function refreshDigest() {
    // Single-flight: the digest can take many seconds (it aggregates a graph
    // query). Skipping while one is pending stops the periodic poll from
    // stacking slow requests.
    if (digestInFlightRef.current) {
      return;
    }
    digestInFlightRef.current = true;
    try {
      const digestResult = await fetchDigest(userId);
      setDigest(digestResult);
    } catch (error) {
      console.error(error);
    } finally {
      digestInFlightRef.current = false;
    }
  }

  async function refreshAll(options?: { silent?: boolean }) {
    const requestedSession = sessionId;
    if (!options?.silent) {
      setStatus("正在刷新记忆视图...");
    }
    // Load the digest out-of-band — it must never block the conversation
    // history from rendering when the user opens a session.
    void refreshDigest();
    try {
      const noteItems = await fetchNotes(userId);
      setNotes(noteItems);
      setAllAskHistory((current) => {
        const merged = new Map<string, AskHistoryView>();
        for (const item of current) {
          merged.set(item.id, item);
        }
        return [...merged.values()].sort((a, b) => b.created_at.localeCompare(a.created_at));
      });
      // Only apply session-scoped state if the user is still on this session;
      // a refresh started before a session switch must not overwrite the thread.
      if (activeSessionRef.current === requestedSession) {
        setSelectedAskId((current) => current ?? askHistory[0]?.id ?? null);
      }
      if (!options?.silent) {
        setStatus("知识库已就绪。");
      }
    } catch (error) {
      console.error(error);
      if (!options?.silent) {
        setStatus("暂时无法连接后端，请启动 FastAPI 后刷新页面。");
      }
    }
  }

  async function handleReviewFeedback(reviewCardId: string, outcome: "remembered" | "forgotten" | "later") {
    setReviewFeedbackPending(`${reviewCardId}:${outcome}`);
    try {
      const result = await submitReviewFeedback(reviewCardId, outcome, userId);
      setStatus(result.message || "复习反馈已记录。");
      const digestResult = await fetchDigest(userId);
      setDigest(digestResult);
    } catch (error) {
      console.error(error);
      setStatus("复习反馈提交失败，请稍后再试。");
    } finally {
      setReviewFeedbackPending(null);
    }
  }

  async function refreshPendingActions() {
    try {
      const response = await fetchPendingActions(userId, "pending");
      setPendingActions(response.items);
    } catch {
      // Silently ignore — pending actions are non-critical
    }
  }

  async function handleConfirmPending(action: PendingActionItem) {
    if (!action.token) return;
    try {
      await confirmPendingAction(action.id, action.token, userId);
      setPendingActions((current) => current.filter((a) => a.id !== action.id));
      void refreshAll();
    } catch (error) {
      console.error("Failed to confirm pending action:", error);
    }
  }

  async function refreshProject(historyItemId: string, reference: ProjectReference) {
    try {
      const project = await fetchInvestigationProject(reference);
      setAskHistory((current) => current.map((item) =>
        item.id === historyItemId
          ? {
              ...item,
              project_state: project.state,
              project_status_reason: project.last_state_reason,
            }
          : item
      ));
      setStatus(`后台调查状态：${project.state}`);
    } catch (error) {
      console.error(error);
      setStatus("暂时无法读取后台调查进度。");
    }
  }

  async function setProjectPaused(
    historyItemId: string,
    reference: ProjectReference,
    paused: boolean,
  ) {
    try {
      const project = await setInvestigationProjectPaused(reference, paused);
      setAskHistory((current) => current.map((item) =>
        item.id === historyItemId
          ? {
              ...item,
              project_state: project.state,
              project_status_reason: project.last_state_reason,
            }
          : item
      ));
      setStatus(paused ? "后台调查已暂停。" : "后台调查已恢复。 ");
    } catch (error) {
      console.error(error);
      setStatus(paused ? "暂停后台调查失败。" : "恢复后台调查失败。 ");
    }
  }

  async function handleRejectPending(action: PendingActionItem, reason = "") {
    try {
      await rejectPendingAction(action.id, userId, reason);
      setPendingActions((current) => current.filter((a) => a.id !== action.id));
    } catch (error) {
      console.error("Failed to reject pending action:", error);
    }
  }

  async function handleSearchHistory(query: string) {
    setHistorySearchQuery(query);
    if (!query.trim()) {
      void refreshAll();
      return;
    }
    setIsSearchingHistory(true);
    const normalizedQuery = query.trim().toLowerCase();
    setAskHistory(allAskHistory.filter((item) => item.user_id === userId
      && (item.question.toLowerCase().includes(normalizedQuery)
        || item.answer.toLowerCase().includes(normalizedQuery)
        || item.messages?.some((message) => message.text.toLowerCase().includes(normalizedQuery))),
    ));
    setIsSearchingHistory(false);
  }

  function closeConversationStream() {
    attachmentUploadRef.current?.abort();
    attachmentUploadRef.current = null;
    setIsUploading(false);
  }

  function onEntry(event: FormEvent) {
    event.preventDefault();
    void sendInput("followup");
  }

  async function sendInput(mode: SessionInput["mode"]) {
    const text = question.trim();
    if (!sessionId || creating || !text || sending || attachmentUploadRef.current) return;
    if (/^\/goal(?:\s|$)/i.test(text)) {
      if (pendingFile) setStatus("请先用普通消息发送附件，再单独提交 /goal 命令。");
      else await submitGoalCommand(text);
      return;
    }
    if (/^\/plan$/i.test(text)) {
      if (pendingFile) setStatus("请把附件和任务一起发送，或单独提交 /plan。");
      else await submitPlanMode("enter", planTarget, text);
      return;
    }
    if (mode === "steer" && (!activeTurnId || !canSteer || pendingFile || planDraft || /^\/plan\s/i.test(text))) return;
    setSending(true);
    try {
      const pending = readUnconfirmedInput(conversationKey);
      const retry = pending?.text === text && pending.mode === mode && !pendingFile
        && (pending.mode !== "steer" || pending.target_turn_id === activeTurnId);
      let input: SessionInput;
      if (retry && pending) {
        input = pending;
      } else if (mode === "steer" && activeTurnId) {
        input = {mode, text, target_turn_id: activeTurnId, client_request_id: crypto.randomUUID()};
      } else {
        let input_artifact_refs: Extract<SessionInput, {mode: "followup"}>["input_artifact_refs"];
        if (pendingFile) {
          const controller = new AbortController();
          attachmentUploadRef.current = controller;
          setIsUploading(true);
          const attachment = await uploadConversationAttachment(pendingFile, controller.signal);
          if (controller.signal.aborted) return;
          input_artifact_refs = [attachment.resource.resource_ref];
          setPendingFile(null);
        }
        input = {mode: "followup", text, client_request_id: crypto.randomUUID(), input_artifact_refs,
          plan_mode: planDraft};
      }
      rememberUnconfirmedInput(conversationKey, input);
      const receipt = await submitSessionInput(sessionId, input);
      rememberUnconfirmedInput(conversationKey);
      if (activeSessionRef.current !== sessionId) return;
      setQuestion((draft) => draft.trim() === text ? "" : draft);
      if (mode === "followup") setPlanDraftKey(null);
      setStatus(receipt.state === "bound" ? "已接入轮次。" : receipt.state === "queued" ? "已受理。" : "该条输入已结束。");
      setRefreshTurnVersion((value) => value + 1);
    } catch (error) {
      if (error instanceof ConversationTurnError && error.status >= 400 && error.status < 500
          && error.status !== 408 && error.status !== 429) {
        rememberUnconfirmedInput(conversationKey);
      }
      if (activeSessionRef.current === sessionId) {
        setStatus(error instanceof Error ? error.message : "暂时无法确认受理，请重试。");
      }
    } finally {
      attachmentUploadRef.current = null;
      setIsUploading(false);
      setSending(false);
    }
  }

  async function withdrawInput(requestId: string) {
    try {
      await withdrawSessionInput(sessionId, requestId);
      if (activeSessionRef.current !== sessionId) return;
      setStatus("已撤回输入。");
      setRefreshTurnVersion((value) => value + 1);
    } catch (error) {
      if (activeSessionRef.current === sessionId) setStatus(error instanceof Error ? error.message : "无法撤回。");
    }
  }

  async function submitPlanMode(action: PlanModeCommand["action"], targetTurnId?: string, slashCommand?: string) {
    if (!sessionId || creating || planCommandBusy) return;
    const pending = pendingPlanCommand.current;
    const command = pending?.key === conversationKey && pending.command.action === action
      && pending.command.target_turn_id === targetTurnId ? pending.command
      : {action, target_turn_id: targetTurnId, client_request_id: crypto.randomUUID()};
    pendingPlanCommand.current = {key: conversationKey, command};
    setPlanCommandBusy(true);
    try {
      const result = await setSessionPlanMode(sessionId, command);
      pendingPlanCommand.current = null;
      if (activeSessionRef.current !== sessionId) return;
      if (slashCommand) setQuestion((draft) => draft.trim() === slashCommand ? "" : draft);
      setPlanDraftKey(null);
      const status = result.state === "refused" ? result.reason ?? "当前任务无法进入规划。"
        : result.state === "cancelled" ? "规划已取消。"
        : result.target_turn_id === null ? "下一条任务将先审阅方案。"
        : result.state === "queued" ? "将在下一个步骤进入规划。" : "已进入规划。";
      setStatus(status);
      setRefreshTurnVersion((value) => value + 1);
    } catch (error) {
      if (error instanceof ConversationTurnError && error.status >= 400 && error.status < 500
          && error.status !== 408 && error.status !== 429) pendingPlanCommand.current = null;
      if (activeSessionRef.current === sessionId) setStatus(error instanceof Error ? error.message : "规划选择未提交。");
    } finally {
      setPlanCommandBusy(false);
    }
  }

  async function submitGoalCommand(command: string) {
    try {
      const result = await sessionGoal(sessionId, {command});
      if (activeSessionRef.current !== sessionId) return;
      setRefreshTurnVersion((value) => value + 1);
      setQuestion((draft) => draft.trim() === command ? "" : draft);
      setStatus(result.goal ? "已读取当前会话目标。" : "当前会话没有目标。");
    } catch (error) {
      if (activeSessionRef.current === sessionId) setStatus(error instanceof Error ? error.message : "目标命令执行失败。");
    }
  }

  async function resumeGoalReport(turnId: string) {
    try {
      const reply = await resumeConversationTurn(sessionId, turnId);
      if (activeSessionRef.current !== reply.session_id) return;
      if ("answer" in reply && reply.disposition === "waiting_results") {
        setStatus(reply.answer);
        return;
      }
      setRefreshTurnVersion((value) => value + 1);
    } catch (error) {
      if (activeSessionRef.current === sessionId) setStatus(error instanceof Error ? error.message : "暂时无法恢复本轮。");
    }
  }

  async function stopTurn(turnId: string) {
    setStoppingTurn(turnId);
    try {
      await stopConversationTurn(sessionId, turnId);
    } catch (error) {
      if (activeSessionRef.current === sessionId) setStatus(error instanceof Error ? error.message : "暂时无法停止本轮。");
    } finally {
      setStoppingTurn((current) => current === turnId ? null : current);
    }
  }

  async function startNewDialog() {
    if (creation.current) return;
    const controller = new AbortController();
    creation.current = controller;
    setCreating(true);
    try {
      const id = await requestSession(controller.signal);
      if (controller.signal.aborted) return;
      await openSession(id);
      setStatus("已开始新对话，可以继续追问。");
    } catch (error) {
      if (!controller.signal.aborted) setStatus(error instanceof Error ? error.message : "创建会话失败，请重试。");
    } finally {
      if (creation.current === controller) {
        creation.current = null;
        setCreating(false);
      }
    }
  }

  async function openSession(targetSessionId: string) {
    if (targetSessionId === sessionId) {
      setActiveTab("ask");
      return;
    }
    closeConversationStream();
    setPendingFile(null);
    setInbox([]);
    setActiveTurnId(null);
    const history = allAskHistory.filter((item) => item.session_id === targetSessionId && item.user_id === userId);
    setAskHistory(history);
    setSelectedAskId(history[0]?.id ?? null);
    setQuestion("");
    setHistorySearchQuery("");
    setExpandedPlans(new Set());
    setSessionId(targetSessionId);
    localStorage.setItem("personal-agent-session-id", targetSessionId);
    setStatus("正在加载对话历史...");
    setActiveTab("ask");
  }

  function onFileSelect() {
    const fileInput = fileInputRef.current;
    if (!fileInput?.files?.length) {
      return;
    }
    const file = fileInput.files[0];
    setQuestion((draft) => !draft.trim() || draft === `请概述附件 ${pendingFile?.name}。` ? `请概述附件 ${file.name}。` : draft);
    setPendingFile(file);
    if (fileInput) {
      fileInput.value = "";
    }
    setActiveTab("ask");
  }

  function dismissPendingFile() {
    setQuestion((draft) => draft === `请概述附件 ${pendingFile?.name}。` ? "" : draft);
    setPendingFile(null);
  }

  async function onRetryGraphSync(note: Note) {
    setIsRetryingGraphSync(true);
    setStatus(`正在重试 ${note.title} 的图谱同步...`);
    try {
      const result = await retryGraphSync(note.id);
      await refreshAll();
      setStatus(
        result.queued
          ? "图谱同步重试已加入队列，稍后刷新即可看到最新状态。"
          : "当前还没有配置图谱同步。"
      );
    } catch (error) {
      console.error(error);
      setStatus("重试图谱同步失败，请检查后端日志。");
    } finally {
      setIsRetryingGraphSync(false);
    }
  }

  async function onResetDebugData() {
    const confirmed = window.confirm(
      "这会清空 Postgres 中全部业务与 checkpoint 数据、data/uploads 下全部源文件，以及配置的 Neo4j 数据库中除 eval manifest 缓存分组外的图谱节点和关系。此操作影响所有用户且不可撤销，确定继续吗？"
    );
    if (!confirmed) {
      return;
    }

    setIsResettingData(true);
    setStatus("正在清空调试数据...");
    try {
      const result = await resetDebugData();
      closeConversationStream();
      setInbox([]);
      setActiveTurnId(null);
      clearPendingTurns();
      setQuestion("");
      setAskHistory([]);
      setAllAskHistory([]);
      setSelectedAskId(null);
      const nextSessionId = await requestSession();
      setSessionId(nextSessionId);
      localStorage.setItem("personal-agent-session-id", nextSessionId);
      localStorage.removeItem("personal-agent-session-summaries");
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
      await refreshAll();
      setStatus(
        `调试数据已清空：Postgres 清空 ${result.truncated_postgres_tables} 张表共 ${result.deleted_postgres_rows} 行（含 ${result.deleted_notes} 条笔记、${result.deleted_checkpoints} 条 checkpoint）；同时删除 ${result.deleted_upload_files} 个上传文件和 ${result.deleted_graph_nodes} 个非 eval 缓存 Neo4j 图谱节点。`
      );
    } catch (error) {
      console.error(error);
      setStatus("清空调试数据失败，请检查后端日志。");
    } finally {
      setIsResettingData(false);
    }
  }

  const filteredNotes = filterNotes(notes, selectedEntity, selectedRelationFact);
  const entityStats = deriveEntityStats(filterNotes(notes, null, selectedRelationFact));
  const relationViews = deriveRelationViews(filterNotes(notes, selectedEntity, null));
  const timelineEvents = deriveTimelineEvents(filteredNotes);
  const hasGraphFilter = Boolean(selectedEntity || selectedRelationFact);
  const orderedAskHistory = askHistory.filter((item) => item.user_id === userId).sort((left, right) => left.turnNumber && right.turnNumber
    ? left.turnNumber - right.turnNumber : left.created_at.localeCompare(right.created_at));
  const cachedSessions = deriveSessionSummaries(allAskHistory, askHistory, sessionId);
  const sessionSummaries = serverSessions.map((session) => ({
    sessionId: session.session_id, title: session.title,
    details: cachedSessions.find((item) => item.sessionId === session.session_id),
  }));
  const currentSession = cachedSessions.find((item) => item.sessionId === sessionId);
  if (currentSession && !sessionSummaries.some((item) => item.sessionId === sessionId)) {
    sessionSummaries.unshift({sessionId, title: currentSession.title, details: currentSession});
  }

  return (
    <div className="app-shell">
      <div className="ambient ambient-left" />
      <div className="ambient ambient-right" />

      <header className="hero hero-compact">
        <p className="eyebrow">个人知识系统</p>
        <h1>让你的第二大脑真正能和你对话。</h1>
        <p className="hero-copy">
          这里把采集、对话、图谱和复习整理成统一工作台，让你可以围绕个人记忆顺畅切换，而不是在一堆零散页面里来回跳转。
        </p>
      </header>

      <main className="app-shell">
        <aside className="sidebar">
          <div className="sidebar-brand">
            <p className="panel-kicker">工作台</p>
            <h2>功能视图</h2>
          </div>
          <nav className="tab-nav" aria-label="Primary">
            {TABS.map((tab) => (
              <button
                key={tab.id}
                type="button"
                className={`tab-button ${activeTab === tab.id ? "tab-button-active" : ""}`}
                onClick={() => setActiveTab(tab.id)}
              >
                <span className="tab-kicker">{tab.kicker}</span>
                <strong>{tab.label}</strong>
              </button>
            ))}
          </nav>
          <div className="sidebar-status">
            <span className="status-dot" />
            <span>{status}</span>
          </div>
          <div className="sidebar-settings">
            <button
              type="button"
              className={`settings-toggle ${showSettings ? "settings-toggle-active" : ""}`}
              onClick={() => setShowSettings((current) => !current)}
            >
              {showSettings ? "收起设置" : "设置"}
            </button>
            {showSettings ? (
              <div className="settings-panel">
                <label className="settings-field">
                  <span>API Key</span>
                  <input
                    type="password"
                    value={apiKeyInput}
                    onChange={(event) => {
                      projectionRef.current = {key: ""};
                      setObservation(undefined);
                      setModelRefresh(undefined);
                      setAskHistory([]);
                      setAllAskHistory([]);
                      setServerSessions([]);
                      setInbox([]);
                      setSessionGoalView({goal: null});
                      setActiveTurnId(null);
                      setSessionId("");
                      sessionStorage.removeItem(pendingCreation);
                      setApiKeyInput(event.target.value);
                      setApiKey(event.target.value);
                    }}
                    placeholder="输入 API Key..."
                  />
                </label>
                <label className="settings-field">
                  <span>用户 ID</span>
                  <input
                    type="text"
                    value={userId}
                    onChange={(event) => {
                      setUserId(event.target.value);
                      saveUserId(event.target.value);
                    }}
                    placeholder="default"
                  />
                </label>
              </div>
            ) : null}
          </div>
        </aside>

        <section className="content-stage">
          {activeTab === "ask" ? (
            <section className="panel stage-panel">
              <div className="panel-header">
                <p className="panel-kicker">对话</p>
                <h2>直接和你的知识库展开对话</h2>
              </div>
              <div className="filter-toolbar">
                <span>当前对话：{sessionId.slice(0, 8)}</span>
                <input
                  type="text"
                  className="history-search-input"
                  placeholder="搜索问答历史..."
                  value={historySearchQuery}
                  onChange={(e) => {
                    const query = e.target.value;
                    setHistorySearchQuery(query);
                    if (!query.trim()) {
                      void refreshAll();
                    }
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      void handleSearchHistory(historySearchQuery);
                    }
                  }}
                />
                <button
                  type="button"
                  className="secondary-button"
                  disabled={isSearchingHistory}
                  onClick={() => void handleSearchHistory(historySearchQuery)}
                >
                  {isSearchingHistory ? "搜索中..." : "搜索"}
                </button>
                <button type="button" className="secondary-button" disabled={creating} onClick={startNewDialog}>
                  新建对话
                </button>
              </div>

              <div className="ask-chat-shell">
                <aside className="ask-session-list">
                  <div className="sub-panel-header">
                    <p className="panel-kicker">对话</p>
                    <h3>最近会话</h3>
                  </div>
                  <div className="history-list">
                    {sessionSummaries.length ? (
                      sessionSummaries.map((session) => (
                        <button
                          key={session.sessionId}
                          type="button"
                          className={`history-item ${session.sessionId === sessionId ? "history-item-active" : ""}`}
                          disabled={creating}
                          onClick={() => void openSession(session.sessionId)}
                        >
                          <strong>{session.title}</strong>
                          {session.details && <><span>{session.details.lastQuestion}</span>
                            <em>{formatDateTime(session.details.updatedAt)} · {session.details.turnCount} 轮</em></>}
                        </button>
                      ))
                    ) : (
                      <p className="empty-copy">你的历史会话会显示在这里。</p>
                    )}
                  </div>
                </aside>

                <div className="ask-chat-main">
                  {observationStatus !== "live" && observationStatus !== "empty" && <p className="conversation-observation-status" role="status">
                    {observationStatus === "unavailable" ? "当前无法读取此会话。"
                      : observationStatus === "reconnecting" ? "会话连接中断，正在重连。" : "正在同步会话。"}
                    {observationStatus !== "unavailable" && orderedAskHistory.length > 0 && " 显示上次记录。"}
                  </p>}
                  {modelRefresh?.key === conversationKey && observationStatus !== "unavailable" && observationStatus !== "empty" &&
                    <SessionModelChooser key={conversationKey} sessionId={sessionId} refreshVersion={modelRefresh.version} />}
                  {sandboxSelectionView?.key === conversationKey &&
                    <SessionSandboxChooser key={conversationKey} sessionId={sessionId} observed={sandboxSelectionView.selection} />}
                  {sessionGoalView.goal && <div className="step-output-card">
                    <strong>{sessionGoalView.goal.objective}</strong>
                    <p>会话目标 · {({active: "进行中", paused: "已暂停", blocked: "已阻塞", complete: "已完成"})[sessionGoalView.goal.phase]}
                      {" · "}{sessionGoalView.goal.roundsStarted} / {sessionGoalView.goal.maxGoalRounds} 轮</p>
                    {sessionGoalView.goal.blockedReason && <p>{sessionGoalView.goal.blockedReason.message}</p>}
                  </div>}
                  <div className="ask-chat-thread">
                  {orderedAskHistory.length ? (
                    orderedAskHistory.map((item) => {
                      const userMessages = item.messages?.filter(isTurnInputMessage) ?? [];
                      const turnMessages = item.messages?.filter((message) => !isTurnInputMessage(message)) ?? [];
                      const origin = item.jobResultOriginTurnId
                        ? orderedAskHistory.find((turn) => turn.turnId === item.jobResultOriginTurnId) : undefined;
                      const activity = describeTurnActivity(item);
                      const liveTurn = observing && item.session_id === sessionId;
                      return (
                      <div key={item.id} id={item.turnId ? `turn-${item.turnId}` : undefined} className="chat-turn">
                        {(userMessages.length > 0 || item.taskOrigin || item.inputArtifacts?.length) && <article className="chat-bubble chat-bubble-user">
                          <div className="chat-meta">
                            <span>你</span>
                            <time>{formatDateTime(item.created_at)}</time>
                          </div>
                          {userMessages.map((message) => <ConversationMessageBody key={message.source.slot} message={message} />)}
                          {item.inputArtifacts?.map((file) => <button type="button" key={file.download_url}
                            onClick={() => void downloadConversationResource(file).catch((error: Error) => setStatus(error.message))}>
                            {file.resource.filename}
                          </button>)}
                          {item.taskOrigin && item.turnId && <TaskOutcomePanel sessionId={item.session_id} turnId={item.turnId}
                            observedSeq={observation?.key === conversationKey ? observation.seq : undefined} />}
                        </article>}

                        <article className="chat-bubble chat-bubble-agent">
                          <div className="chat-meta">
                            <span>{item.goalRound ? `Goal 第 ${item.goalRound.round_number} 轮 · ${item.goalRound.objective}`
                              : item.jobResultOriginTurnId ? "后台作业结果" : "Agent"}
                              {origin?.turnId && <a href={`#turn-${encodeURIComponent(origin.turnId)}`}> · 来自第 {origin.turnNumber} 轮</a>}
                            </span>
                            <em className={`history-state history-state-${activity.tone}`} role="status">
                              {!liveTurn && item.activity.state !== "finished" && "上次记录 · "}{activity.label}
                            </em>
                          </div>
                          {activity.details.length > 0 && <ul className="turn-activity-details" aria-label="其余活动">
                            {activity.details.map((detail) => <li key={detail}>{detail}</li>)}
                          </ul>}
                          {liveTurn && item.turnId && item.turnId === activeTurnId
                            && (item.model_retry || item.disposition === "question_required" || item.disposition === "confirmation_required") &&
                            <button type="button" disabled={stoppingTurn === item.turnId}
                              onClick={() => void stopTurn(item.turnId!)}>停止本轮</button>}
                          {turnMessages.map((message) => <ConversationMessageBody key={message.source.slot} message={message}
                            renderAnswer={(text) => renderHighlightedAnswer(text, activeCitationKey, item.citations)} />)}
                          {item.planMode && <PlanReviewHistory mode={item.planMode} />}
                          {item.todo && <TodoProgress todo={item.todo} />}
                          {liveTurn && item.goalRound && item.turnId && item.activity.state === "waiting_results"
                            && sessionGoalView.goal?.id === item.goalRound.goal_id
                            && ["complete", "blocked"].includes(sessionGoalView.goal.phase)
                            && <button type="button" onClick={() => void resumeGoalReport(item.turnId!)}>恢复本轮报告</button>}
                          {item.turnId && <ConversationMetricsPanel key={item.turnId} turn={item.turnId} session={item.session_id}
                            traceRevision={item.traceRevision} closedSteps={item.closedSteps} />}
                          {item.resources?.map((resource) => (
                            <button key={resource.download_url} type="button"
                              onClick={() => { void downloadConversationResource(resource).catch((error: Error) => setStatus(error.message)); }}>
                              {resource.resource.filename}
                            </button>
                          ))}
                          {item.intent_reason ? (
                            <div className="route-progress">
                              <span>路由判断</span>
                              <strong>{(item.intents ?? ["unknown"]).map(translateIntent).join(" → ")}</strong>
                              <p>{item.intent_reason}</p>
                            </div>
                          ) : null}
                          {item.captured_preview ? (
                            <div className="step-output-card">
                              <span>已采集内容</span>
                              {item.captured_title ? <strong>{item.captured_title}</strong> : null}
                              <p>{item.captured_preview}</p>
                            </div>
                          ) : null}
                          {item.project_reference ? (
                            <div className="step-output-card project-progress-card">
                              <span>后台调查</span>
                              <strong>{item.project_reference.title}</strong>
                              <p>{item.project_reference.goal}</p>
                              <p>
                                状态：{item.project_state ?? item.project_reference.state}
                                {item.project_status_reason ? ` · ${item.project_status_reason}` : ""}
                              </p>
                              <button
                                type="button"
                                className="secondary-button"
                                onClick={() => void refreshProject(item.id, item.project_reference!)}
                              >
                                刷新进度
                              </button>
                              {(item.project_state ?? item.project_reference.state) === "paused" ? (
                                <button
                                  type="button"
                                  className="secondary-button"
                                  onClick={() => void setProjectPaused(item.id, item.project_reference!, false)}
                                >
                                  恢复调查
                                </button>
                              ) : (
                                <button
                                  type="button"
                                  className="secondary-button"
                                  onClick={() => void setProjectPaused(item.id, item.project_reference!, true)}
                                >
                                  暂停调查
                                </button>
                              )}
                            </div>
                          ) : null}
                          {item.error ? <p className="sync-error">{item.error}</p> : null}
                          {item.steps?.length ? (
                            <div className="plan-panel">
                              <button
                                type="button"
                                className="plan-toggle"
                                onClick={() =>
                                  setExpandedPlans((prev) => {
                                    const next = new Set(prev);
                                    if (next.has(item.id)) next.delete(item.id);
                                    else next.add(item.id);
                                    return next;
                                  })
                                }
                              >
                                Agent 执行步骤 {item.steps.length} 步
                                <span className="plan-toggle-icon">
                                  {expandedPlans.has(item.id) ? " ▾" : " ▸"}
                                </span>
                              </button>
                              {expandedPlans.has(item.id) ? (
                                <ol className="steps-list">
                                  {item.steps.map((ps, idx) => {
                                    const actionType = ps.action_type || (ps as Record<string, unknown>).step as string || "?";
                                    const toolName = ps.tool_name ?? (ps as Record<string, unknown>).tool as string;
                                    const riskLabel = translateRiskLevel(ps.risk_level ?? "low");
                                    return (
                                      <li key={ps.step_id || idx} className="step-item">
                                        <span className="step-type">[{translateExecutionStep(actionType)}]</span>
                                        <span className="step-desc">{ps.description || actionType}</span>
                                        {toolName ? <span className="step-tool">{toolName}</span> : null}
                                        {riskLabel ? <span className="step-risk">{riskLabel}</span> : null}
                                        {ps.requires_confirmation ? <span className="step-confirm">待确认</span> : null}
                                        {ps.validation_warnings?.map((w, wi) => (
                                          <span key={wi} className="step-warning" title={w}>警告</span>
                                        ))}
                                        <span className={`step-status status-${ps.status}`}>{ps.status}</span>
                                        {ps.retry_count && ps.retry_count > 0 ? <span className="step-retry" title={`重试了 ${ps.retry_count} 次`}>重试{ps.retry_count}</span> : null}
                                        {ps.output_preview ? (
                                          <div className="step-output">
                                            <span>{ps.output_label ?? "步骤输出"}</span>
                                            {ps.output_title ? <strong>{ps.output_title}</strong> : null}
                                            <p>{ps.output_preview}</p>
                                          </div>
                                        ) : null}
                                      </li>
                                    );
                                  })}
                                </ol>
                              ) : null}
                            </div>
                          ) : item.execution_trace?.length ? (
                            <div className="plan-panel">
                              <button
                                type="button"
                                className="plan-toggle"
                                onClick={() =>
                                  setExpandedPlans((prev) => {
                                    const next = new Set(prev);
                                    if (next.has(item.id)) next.delete(item.id);
                                    else next.add(item.id);
                                    return next;
                                  })
                                }
                              >
                                Agent 执行路径
                                <span className="plan-toggle-icon">
                                  {expandedPlans.has(item.id) ? " ▾" : " ▸"}
                                </span>
                              </button>
                              {expandedPlans.has(item.id) ? (
                                <ol className="steps-list">
                                  {item.execution_trace.map((trace, idx) => (
                                    <li key={idx} className="step-item step-trace">
                                      <span className="step-desc">{trace}</span>
                                    </li>
                                  ))}
                                </ol>
                              ) : null}
                            </div>
                          ) : null}
                          {item.citations?.length ? (
                            <div className="citation-list">
                              {item.citations.map((citation, index) => {
                                const citeKey = `${item.id}-${citation.note_id}-${citation.relation_fact ?? index}`;
                                const isActive = activeCitationKey === citeKey;
                                return (
                                  <article
                                    key={citeKey}
                                    className={`citation-item ${isActive ? "citation-item-active" : ""}`}
                                    onClick={() =>
                                      setActiveCitationKey((current) =>
                                        current === citeKey ? null : citeKey
                                      )
                                    }
                                  >
                                    <strong>{citation.title}</strong>
                                    {citation.relation_fact ? <em>{citation.relation_fact}</em> : null}
                                    <span>{citation.snippet}</span>
                                  </article>
                                );
                              })}
                            </div>
                          ) : null}
                        </article>
                      </div>
                      );
                    })
                  ) : (
                    <div className="ask-empty-state">
                      <p className="empty-copy">先开始一轮对话吧，后续追问会自动留在同一个会话里。</p>
                    </div>
                  )}
                </div>

                {pendingFile ? (
                  <div className="pending-file-bar">
                    <span className="pending-file-icon">📄</span>
                    <span className="pending-file-name">{pendingFile.name}</span>
                    <button
                      type="button"
                      className="pending-file-dismiss"
                      onClick={dismissPendingFile}
                      disabled={isUploading}
                    >
                      ✕
                    </button>
                  </div>
                ) : null}
                <div className="ask-composer-file-row">
                  <input
                    type="file"
                    ref={fileInputRef}
                    className="file-input-hidden"
                    onChange={onFileSelect}
                  />
                </div>
                {pendingRequests.map(({turnId, pendingInteraction}) => turnId && pendingInteraction && (
                  <PendingInteractionCard key={JSON.stringify([conversationKey, turnId, pendingInteraction.type, pendingInteraction.request_id])}
                    sessionId={sessionId} turnId={turnId} request={pendingInteraction} />
                ))}
                {inbox.some((item) => item.state === "queued" || item.state === "undelivered") ? (
                  <section className="input-inbox" aria-label="会话收件箱">
                    {inbox.filter((item) => item.state === "queued" || item.state === "undelivered").map((item) => (
                      <div key={item.client_request_id} className="input-inbox-row">
                        <span>{item.state === "undelivered" ? "未接入" : item.mode === "steer" ? "待补充" : "已排队"}</span>
                        <span>{item.text ?? inputReason(item.reason)}</span>
                        {item.blocked_by_turn_id ? <small>{inputReason(item.reason)} · {item.blocked_by_turn_id}</small> : null}
                        {item.state === "queued" ? <button type="button" onClick={() => void withdrawInput(item.client_request_id)}>撤回</button> : null}
                      </div>
                    ))}
                  </section>
                ) : null}
                <form onSubmit={onEntry} className="ask-composer">
                  <textarea
                    value={question}
                    disabled={isUploading}
                    onChange={(event) => setQuestion(event.target.value)}
                    placeholder="输入消息，或附上文件…"
                    rows={3}
                  />
                  <div className="ask-composer-actions">
                    <span className="composer-hint">可附上文件，交给 Agent 在当前会话中读取。</span>
                    {activePlanning || queuedPlan
                      ? <button type="button" className="secondary-button" disabled={planCommandBusy}
                          onClick={() => void submitPlanMode("cancel", activePlanning ? planTarget : planSelection?.target_turn_id ?? undefined)}>
                          {activePlanning ? "取消规划" : "取消先审方案"}
                        </button>
                      : <button type="button" className="secondary-button" aria-pressed={planDraft}
                          disabled={sending || planCommandBusy || activeTurn?.planMode?.phase === "review"}
                          onClick={() => planTarget ? void submitPlanMode("enter", planTarget)
                            : setPlanDraftKey(planDraft ? null : conversationKey)}>
                          {planDraft ? "已选先审方案" : "先审方案"}
                        </button>}
                    <button
                      type="button"
                      className="secondary-button"
                      disabled={sending}
                      onClick={() => fileInputRef.current?.click()}
                    >
                      {isUploading ? "上传中..." : "上传文件"}
                    </button>
                    {canSteer ? (
                      <button type="button" className="secondary-button" disabled={sending || !question.trim() || Boolean(pendingFile) || planDraft || /^\/plan(?:\s|$)/i.test(question.trim())}
                        onClick={() => void sendInput("steer")}>补充当前轮</button>
                    ) : null}
                    <button type="submit" disabled={!sessionId || creating || sending || !question.trim()}>
                      {observing && activeTurnId ? "排到下一轮" : "发送"}
                    </button>
                  </div>
                </form>
                </div>
              </div>
            </section>
          ) : null}

          {activeTab === "graph" ? (
            <section className="panel stage-panel">
              <div className="panel-header">
                <p className="panel-kicker">Knowledge Graph</p>
                <h2>知识图谱全局拓扑</h2>
              </div>
              <div className="filter-toolbar">
                <span>{hasGraphFilter ? `已筛出 ${filteredNotes.length} 条笔记` : `共 ${notes.length} 条笔记`}</span>
                {selectedEntity ? <span className="filter-chip">实体：{selectedEntity}</span> : null}
                {selectedRelationFact ? <span className="filter-chip">关系：{selectedRelationFact}</span> : null}
                {hasGraphFilter ? (
                  <button type="button" className="secondary-button" onClick={() => clearFilters(setSelectedEntity, setSelectedRelationFact)}>
                    清空筛选
                  </button>
                ) : null}
              </div>
              <GraphPanel
                userId={userId}
                selectedEntity={selectedEntity}
                onSelectEntity={setSelectedEntity}
                onSelectRelation={setSelectedRelationFact}
              />
            </section>
          ) : null}

          {activeTab === "digest" ? (
            <section className="panel stage-panel">
              <div className="panel-header">
                <p className="panel-kicker">摘要</p>
                <h2>看看今天最值得关注的内容</h2>
              </div>
              <pre className="digest-block">{digest?.message ?? "暂时还没有摘要内容。"}</pre>
              <div className="review-grid">
                {(digest?.due_reviews ?? []).map((review) => (
                  <article key={review.id} className="review-card">
                    <p>{review.prompt}</p>
                    <span>到期时间：{new Date(review.due_at).toLocaleString()}</span>
                    <div className="review-actions">
                      <button
                        type="button"
                        className="mini-chip"
                        disabled={reviewFeedbackPending !== null}
                        onClick={() => void handleReviewFeedback(review.id, "remembered")}
                      >
                        记得
                      </button>
                      <button
                        type="button"
                        className="mini-chip"
                        disabled={reviewFeedbackPending !== null}
                        onClick={() => void handleReviewFeedback(review.id, "forgotten")}
                      >
                        忘了
                      </button>
                      <button
                        type="button"
                        className="mini-chip"
                        disabled={reviewFeedbackPending !== null}
                        onClick={() => void handleReviewFeedback(review.id, "later")}
                      >
                        稍后
                      </button>
                    </div>
                  </article>
                ))}
              </div>
            </section>
          ) : null}

          {activeTab === "timeline" ? (
            <section className="panel stage-panel">
              <div className="panel-header">
                <p className="panel-kicker">Timeline</p>
                <h2>沿着时间线观察知识如何逐步累积</h2>
              </div>
              <div className="filter-toolbar">
                <span>{hasGraphFilter ? `显示 ${timelineEvents.length} 条匹配事件` : `最近 ${timelineEvents.length} 条事件`}</span>
                {selectedEntity ? <span className="filter-chip">实体：{selectedEntity}</span> : null}
                {selectedRelationFact ? <span className="filter-chip">关系：{selectedRelationFact}</span> : null}
              </div>
              <div className="timeline-list">
                {timelineEvents.length ? (
                  timelineEvents.map((event) => (
                    <article key={event.id} className="timeline-card">
                      <span className="timeline-date">{formatDateTime(event.createdAt)}</span>
                      <h3>{event.title}</h3>
                      <p>{event.summary}</p>
                      {event.entityNames.length ? (
                        <div className="mini-row">
                          {event.entityNames.map((entityName) => (
                            <button
                              key={entityName}
                              type="button"
                              className="mini-chip"
                              onClick={() =>
                                setSelectedEntity((current) => (current === entityName ? null : entityName))
                              }
                            >
                              {entityName}
                            </button>
                          ))}
                        </div>
                      ) : null}
                      {event.relationFacts.length ? (
                        <div className="timeline-facts">
                          {event.relationFacts.map((fact) => (
                            <button
                              key={fact}
                              type="button"
                              onClick={() =>
                                setSelectedRelationFact((current) => (current === fact ? null : fact))
                              }
                            >
                              {fact}
                            </button>
                          ))}
                        </div>
                      ) : null}
                    </article>
                  ))
                ) : (
                  <p className="empty-copy">暂时还没有笔记历史。</p>
                )}
              </div>
            </section>
          ) : null}

          {activeTab === "memory" ? (
            <section className="panel stage-panel">
              <div className="panel-header">
                <p className="panel-kicker">记忆</p>
                <h2>知识库中的最近笔记</h2>
              </div>
              <div className="filter-toolbar">
                <span>{hasGraphFilter ? `当前图谱筛选命中 ${filteredNotes.length} 条笔记` : `当前共有 ${notes.length} 条记忆`}</span>
                {selectedEntity ? <span className="filter-chip">实体：{selectedEntity}</span> : null}
                {selectedRelationFact ? <span className="filter-chip">关系：{selectedRelationFact}</span> : null}
              </div>
              <div className="notes-grid">
                {filteredNotes.length ? (
                  filteredNotes.map((note) => (
                    <article key={note.id} className="note-card">
                      <h3>{note.title}</h3>
                      <p>{note.summary}</p>
                      {note.source_ref ? (
                        <div className="note-meta-row">
                          <span className={`sync-pill sync-${note.graph_sync_status ?? "idle"}`}>
                            图谱 {translateGraphStatus(note.graph_sync_status ?? "idle")}
                          </span>
                          {note.graph_sync_status === "failed" || note.graph_sync_status === "idle" ? (
                            <button
                              type="button"
                              className="secondary-button"
                              disabled={isRetryingGraphSync}
                              onClick={() => void onRetryGraphSync(note)}
                            >
                              重试同步
                            </button>
                          ) : null}
                          {note.graph_sync_error ? (
                            <span className="sync-error" title={note.graph_sync_error}>
                              {note.graph_sync_error}
                            </span>
                          ) : null}
                        </div>
                      ) : null}
                      {note.source_ref ? (
                        <p className={`sync-hint sync-hint-${note.graph_sync_status ?? "idle"}`}>
                          {describeGraphStatus(note)}
                        </p>
                      ) : null}
                      <div className="tag-row">
                        {note.tags.map((tag) => (
                          <span key={tag}>{tag}</span>
                        ))}
                      </div>
                      {note.entity_names?.length ? (
                        <div className="mini-row">
                          {note.entity_names.slice(0, 5).map((entityName) => (
                            <button
                              key={entityName}
                              type="button"
                              className="mini-chip"
                              onClick={() =>
                                setSelectedEntity((current) => (current === entityName ? null : entityName))
                              }
                            >
                              {entityName}
                            </button>
                          ))}
                        </div>
                      ) : null}
                    </article>
                  ))
                ) : (
                  <p className="empty-copy">
                    {notes.length ? "没有笔记符合当前筛选条件。" : "还没有任何笔记，先记录下你的第一个想法吧。"}
                  </p>
                )}
              </div>
            </section>
          ) : null}

          <div className="danger-zone">
            <div>
              <p className="sub-panel-title">调试重置</p>
              <p className="danger-copy">
                一键清空 Postgres 中全部业务及 checkpoint 数据、所有上传源文件，以及配置的 Neo4j 数据库中除 eval manifest 缓存分组外的图谱数据。
                此操作影响所有用户，仅适用于开发调试。
              </p>
            </div>
            <button
              type="button"
              className="danger-button"
              disabled={isResettingData}
              onClick={() => void onResetDebugData()}
            >
              {isResettingData ? "清空中..." : "一键清空调试数据"}
            </button>
          </div>
        </section>
      </main>
    </div>
  );
}

function clearFilters(
  setEntity: Dispatch<SetStateAction<string | null>>,
  setRelation: Dispatch<SetStateAction<string | null>>
) {
  setEntity(null);
  setRelation(null);
}

function deriveEntityStats(notes: Note[]): EntityStat[] {
  const stats = new Map<string, EntityStat>();
  for (const note of notes) {
    for (const entityName of note.entity_names ?? []) {
      const current = stats.get(entityName);
      if (current) {
        current.count += 1;
        if (note.created_at > current.latestAt) {
          current.latestAt = note.created_at;
        }
      } else {
        stats.set(entityName, {
          name: entityName,
          count: 1,
          latestAt: note.created_at,
        });
      }
    }
  }

  return [...stats.values()]
    .sort((left, right) => right.count - left.count || right.latestAt.localeCompare(left.latestAt))
    .slice(0, 16);
}

function filterNotes(notes: Note[], selectedEntity: string | null, selectedRelationFact: string | null): Note[] {
  return notes.filter((note) => {
    const entityMatch = !selectedEntity || (note.entity_names ?? []).includes(selectedEntity);
    const relationMatch = !selectedRelationFact || (note.relation_facts ?? []).includes(selectedRelationFact);
    return entityMatch && relationMatch;
  });
}

function deriveRelationViews(notes: Note[]): RelationView[] {
  const stats = new Map<string, RelationView>();
  for (const note of notes) {
    for (const fact of note.relation_facts ?? []) {
      const parsed = parseRelationFact(fact);
      const current = stats.get(fact);
      if (current) {
        current.count += 1;
        if (note.created_at > current.latestAt) {
          current.latestAt = note.created_at;
        }
      } else {
        stats.set(fact, {
          fact,
          source: parsed.source,
          relation: parsed.relation,
          target: parsed.target,
          count: 1,
          latestAt: note.created_at,
        });
      }
    }
  }

  return [...stats.values()]
    .sort((left, right) => right.count - left.count || right.latestAt.localeCompare(left.latestAt))
    .slice(0, 12);
}

function deriveTimelineEvents(notes: Note[]): TimelineEvent[] {
  return [...notes]
    .sort((left, right) => right.created_at.localeCompare(left.created_at))
    .slice(0, 10)
    .map((note) => ({
      id: note.id,
      title: note.title,
      createdAt: note.created_at,
      summary: note.summary,
      entityNames: (note.entity_names ?? []).slice(0, 5),
      relationFacts: (note.relation_facts ?? []).slice(0, 3),
    }));
}

function parseRelationFact(fact: string): { source: string; relation: string; target: string } {
  const spaced = fact.match(/^(.*?)\s+([A-Z_]+)\s+(.*?)$/);
  if (spaced) {
    return {
      source: spaced[1].trim(),
      relation: spaced[2].replaceAll("_", " "),
      target: spaced[3].trim(),
    };
  }

  const includePattern = fact.match(/^(.*?)(包括|有)(.*)$/);
  if (includePattern) {
    return {
      source: includePattern[1].trim(),
      relation: includePattern[2].trim(),
      target: includePattern[3].trim(),
    };
  }

  return {
    source: "笔记",
    relation: "关联到",
    target: fact,
  };
}

function formatDateTime(value: string): string {
  return new Date(value).toLocaleString();
}

function translateExecutionStep(actionType: string): string {
  switch (actionType) {
    case "retrieve": return "检索";
    case "tool_call": return "调用工具";
    case "compose": return "生成回答";
    case "verify": return "校验";
    default: return actionType;
  }
}

function translateIntent(intent: string): string {
  switch (intent) {
    case "capture_text": return "记录文字";
    case "capture_link": return "采集链接";
    case "capture_file": return "采集文件";
    case "analyze_artifact": return "理解附件";
    case "ask": return "检索问答";
    case "summarize_thread": return "总结会话";
    case "delete_knowledge": return "删除知识";
    case "solidify_conversation": return "固化知识";
    case "direct_answer": return "直接回答";
    default: return "待确认";
  }
}

function translateRiskLevel(risk: string): string {
  switch (risk) {
    case "high": return "高风险";
    case "medium": return "中风险";
    default: return "";
  }
}

function translateGraphStatus(status: NonNullable<Note["graph_sync_status"]>): string {
  if (status === "pending") {
    return "同步中";
  }
  if (status === "synced") {
    return "已同步";
  }
  if (status === "failed") {
    return "失败";
  }
  return "未开始";
}

function describeGraphStatus(note: Note): string {
  const status = note.graph_sync_status ?? "idle";
  if (status === "pending") {
    return "正在抽取实体和关系，通常需要 1 到 2 分钟；内容较长时会更久。";
  }
  if (status === "synced") {
    const entityCount = note.entity_names?.length ?? 0;
    const relationCount = note.relation_facts?.length ?? 0;
    return `图谱已完成同步，提取到 ${entityCount} 个实体和 ${relationCount} 条关系。`;
  }
  if (status === "failed") {
    return "图谱同步失败，可以查看错误提示后重新发起同步。";
  }
  return "这条笔记还没有进入图谱同步流程。";
}

function conversationSessionKey(userId: string, sessionId: string): string {
  return `personal-agent-conversation-session:${JSON.stringify([userId, sessionId])}`;
}

const pendingTurnPrefix = "personal-agent-unconfirmed-input:";

function readUnconfirmedInput(key: string): SessionInput | undefined {
  try {
    return JSON.parse(sessionStorage.getItem(pendingTurnPrefix + key) ?? "null") ?? undefined;
  } catch {
    return undefined;
  }
}

function rememberUnconfirmedInput(key: string, input?: SessionInput): void {
  try {
    if (input) sessionStorage.setItem(pendingTurnPrefix + key, JSON.stringify(input));
    else sessionStorage.removeItem(pendingTurnPrefix + key);
  } catch {
    // Browser storage may be unavailable.
  }
}

function inputReason(reason: string | null): string {
  const labels: Record<string, string> = {
    target_closed: "目标轮已关闭", confirmation_required: "等待确认", question_required: "等待回答", waiting_results: "等待后台结果",
    unknown_execution: "等待核对执行结果", earlier_input: "等待前一条输入", running: "等待当前轮收尾",
    attachment_unavailable: "附件已不可用", session_unavailable: "会话不可用",
  };
  return reason ? labels[reason] ?? "等待接入" : "等待接入";
}

function clearPendingTurns(): void {
  try {
    for (const key of Object.keys(sessionStorage)) {
      if (key.startsWith(pendingTurnPrefix)) sessionStorage.removeItem(key);
    }
  } catch {
    // Storage can be disabled.
  }
}

const pendingCreation = "personal-agent-pending-creation";

async function requestSession(signal?: AbortSignal): Promise<string> {
  const requestId = sessionStorage.getItem(pendingCreation) ?? crypto.randomUUID();
  sessionStorage.setItem(pendingCreation, requestId);
  const created = await createSession(requestId, signal);
  signal?.throwIfAborted();
  sessionStorage.removeItem(pendingCreation);
  return created.session_id;
}

function deriveSessionSummaries(
  allHistory: AskHistoryView[],
  currentSessionHistory: AskHistoryView[],
  currentSessionId: string
): SessionSummary[] {
  const allSessions = loadStoredSessionSummaries();
  const currentSummary = summarizeCurrentSession(currentSessionHistory, currentSessionId);
  const merged = new Map<string, SessionSummary>();

  for (const session of summarizeSessionsFromHistory(allHistory)) {
    merged.set(session.sessionId, session);
  }
  for (const session of allSessions) {
    merged.set(session.sessionId, session);
  }
  if (currentSummary) {
    merged.set(currentSummary.sessionId, currentSummary);
    persistSessionSummaries([...merged.values()]);
  }

  return [...merged.values()].sort((left, right) => right.updatedAt.localeCompare(left.updatedAt));
}

function summarizeCurrentSession(
  history: AskHistoryView[],
  sessionId: string
): SessionSummary | null {
  if (!history.length) {
    return {
      sessionId,
      title: `对话 ${sessionId.slice(0, 8)}`,
      lastQuestion: "暂无消息",
      updatedAt: new Date().toISOString(),
      turnCount: 0,
    };
  }

  const first = history[0];
  const last = history[history.length - 1];
  return {
    sessionId,
    title: first.question.slice(0, 24) || `对话 ${sessionId.slice(0, 8)}`,
    lastQuestion: last.question,
    updatedAt: last.created_at,
    turnCount: history.length,
  };
}

function loadStoredSessionSummaries(): SessionSummary[] {
  try {
    const raw = localStorage.getItem("personal-agent-session-summaries");
    if (!raw) {
      return [];
    }
    const parsed = JSON.parse(raw) as SessionSummary[];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function persistSessionSummaries(items: SessionSummary[]) {
  localStorage.setItem(
    "personal-agent-session-summaries",
    JSON.stringify(items.slice(0, 20))
  );
}

function summarizeSessionsFromHistory(history: AskHistoryView[]): SessionSummary[] {
  const grouped = new Map<string, AskHistoryView[]>();
  for (const item of history) {
    const sessionItems = grouped.get(item.session_id) ?? [];
    sessionItems.push(item);
    grouped.set(item.session_id, sessionItems);
  }

  return [...grouped.entries()].map(([sessionId, items]) => {
    const ordered = [...items].sort((left, right) => left.created_at.localeCompare(right.created_at));
    const first = ordered[0];
    const last = ordered[ordered.length - 1];
    return {
      sessionId,
      title: first.question.slice(0, 24) || `对话 ${sessionId.slice(0, 8)}`,
      lastQuestion: last.question,
      updatedAt: last.created_at,
      turnCount: ordered.length,
    };
  });
}

function renderHighlightedAnswer(
  answer: string,
  activeCiteKey: string | null,
  citations?: Citation[],
) {
  if (!activeCiteKey || !citations?.length) {
    return <MarkdownAnswer text={answer} />;
  }

  // Find the active citation
  const activeCitation = citations.find((c, i) => {
    const key = `${c.note_id}-${c.relation_fact ?? i}`;
    return activeCiteKey.includes(key);
  });

  if (!activeCitation) {
    return <MarkdownAnswer text={answer} />;
  }

  // Find text to highlight: prefer snippet, fall back to relation_fact
  const highlightText = activeCitation.snippet || activeCitation.relation_fact;
  if (!highlightText || highlightText.length < 3) {
    return <MarkdownAnswer text={answer} />;
  }

  // Find the best matching substring in the answer
  const matchIndex = answer.indexOf(highlightText.slice(0, 30));
  if (matchIndex < 0) {
    // Try matching relation_fact keywords
    const factWords = (activeCitation.relation_fact || "")
      .split(/\s+/)
      .filter((w) => w.length >= 3);
    if (!factWords.length) {
      return <MarkdownAnswer text={answer} />;
    }

    const parts: React.ReactNode[] = [];
    let remaining = answer;
    let keyIndex = 0;

    for (const word of factWords) {
      const idx = remaining.indexOf(word);
      if (idx >= 0) {
        if (idx > 0) {
          parts.push(<span key={`t-${keyIndex++}`}>{remaining.slice(0, idx)}</span>);
        }
        parts.push(
          <mark key={`m-${keyIndex++}`} className="citation-highlight" data-cite-highlight="true">
            {remaining.slice(idx, idx + word.length)}
          </mark>
        );
        remaining = remaining.slice(idx + word.length);
      }
    }

    if (remaining) {
      parts.push(<span key={`t-${keyIndex++}`}>{remaining}</span>);
    }

    return (
      <p>
        {parts.length ? parts : answer}
      </p>
    );
  }

  // Exact match of first 30 chars of snippet
  const before = answer.slice(0, matchIndex);
  const highlightLen = Math.min(highlightText.length, 160);
  const match = answer.slice(matchIndex, matchIndex + highlightLen);
  const after = answer.slice(matchIndex + highlightLen);

  return (
    <p>
      {before}
      <mark className="citation-highlight" data-cite-highlight="true">
        {match}
      </mark>
      {after}
    </p>
  );
}

// ---- Force-directed Knowledge Graph panel ----

const LABEL_COLORS: Record<string, string> = {
  Technology: "#4a90d9",
  Concept: "#50b87a",
  Person: "#e8854a",
  Organization: "#9b59b6",
  Event: "#e74c3c",
};
const DEFAULT_NODE_COLOR = "#7f8c8d";

function GraphPanel({
  userId,
  selectedEntity,
  onSelectEntity,
  onSelectRelation,
}: {
  userId: string;
  selectedEntity: string | null;
  onSelectEntity: Dispatch<SetStateAction<string | null>>;
  onSelectRelation: Dispatch<SetStateAction<string | null>>;
}) {
  const [topology, setTopology] = useState<GraphTopology | null>(null);
  const [loading, setLoading] = useState(true);
  const [hoverNode, setHoverNode] = useState<string | null>(null);
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setLoading(true);
    fetchGraphTopology(userId)
      .then(setTopology)
      .catch(() => setTopology({ nodes: [], links: [], error: "请求失败" }))
      .finally(() => setLoading(false));
  }, [userId]);

  const data = useCallback(() => {
    if (!topology) return { nodes: [] as any[], links: [] as any[] };
    const nodeIds = new Set(topology.nodes.map((n) => n.id));
    const links = topology.links.filter(
      (l) => nodeIds.has(l.source) && nodeIds.has(l.target)
    );
    const degreeMap = new Map<string, number>();
    for (const l of links) {
      degreeMap.set(l.source, (degreeMap.get(l.source) || 0) + 1);
      degreeMap.set(l.target, (degreeMap.get(l.target) || 0) + 1);
    }
    const nodes = topology.nodes.map((n) => ({
      ...n,
      val: Math.max(2, (degreeMap.get(n.id) || 0) + 1),
      color: LABEL_COLORS[n.labels?.[0] || ""] || DEFAULT_NODE_COLOR,
    }));
    return { nodes, links };
  }, [topology])();

  if (loading) {
    return <div className="graph-container"><p className="empty-copy">加载图谱数据中...</p></div>;
  }
  if (!topology || topology.error || !topology.nodes.length) {
    return (
      <div className="graph-container">
        <p className="empty-copy">
          {topology?.error || "图谱暂无数据，先采集笔记并等待图谱同步完成。"}
        </p>
      </div>
    );
  }

  const neighborSet = new Set<string>();
  if (selectedEntity) {
    const selectedNode = data.nodes.find((n: any) => n.name === selectedEntity);
    if (selectedNode) {
      neighborSet.add(selectedNode.id);
      for (const l of data.links) {
        const src = typeof l.source === "object" ? (l.source as any).id : l.source;
        const tgt = typeof l.target === "object" ? (l.target as any).id : l.target;
        if (src === selectedNode.id) neighborSet.add(tgt);
        if (tgt === selectedNode.id) neighborSet.add(src);
      }
    }
  }

  return (
    <div className="graph-container" ref={containerRef}>
      <ForceGraph2D
        graphData={data}
        width={containerRef.current?.clientWidth || 800}
        height={500}
        nodeLabel={(node: any) => `${node.name}${node.summary ? "\n" + node.summary.slice(0, 80) : ""}`}
        nodeCanvasObject={(node: any, ctx: CanvasRenderingContext2D, globalScale: number) => {
          const label = node.name || "";
          const fontSize = Math.max(10 / globalScale, 3);
          const isHighlighted = !selectedEntity || neighborSet.has(node.id);
          ctx.font = `${fontSize}px sans-serif`;
          ctx.fillStyle = isHighlighted ? (node.color || DEFAULT_NODE_COLOR) : "rgba(180,180,180,0.3)";
          ctx.beginPath();
          ctx.arc(node.x, node.y, node.val || 3, 0, 2 * Math.PI);
          ctx.fill();
          if (globalScale > 0.8 && isHighlighted) {
            ctx.textAlign = "center";
            ctx.textBaseline = "top";
            ctx.fillStyle = hoverNode === node.id ? "#fff" : "rgba(220,220,220,0.9)";
            ctx.fillText(label, node.x, node.y + (node.val || 3) + 2);
          }
        }}
        linkColor={() => "rgba(100,100,100,0.4)"}
        linkWidth={(link: any) => {
          const src = typeof link.source === "object" ? link.source.id : link.source;
          const tgt = typeof link.target === "object" ? link.target.id : link.target;
          return selectedEntity && neighborSet.has(src) && neighborSet.has(tgt) ? 2 : 0.5;
        }}
        onNodeClick={(node: any) => {
          onSelectEntity((current: string | null) => current === node.name ? null : node.name);
        }}
        onLinkClick={(link: any) => {
          if (link.fact) onSelectRelation((current: string | null) => current === link.fact ? null : link.fact);
        }}
        onNodeHover={(node: any) => setHoverNode(node?.id || null)}
        backgroundColor="transparent"
        cooldownTicks={80}
      />
    </div>
  );
}
